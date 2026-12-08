import { execFileSync } from "node:child_process";
import { existsSync, mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

import ts from "typescript";
import { afterAll, beforeAll, describe, expect, it } from "vitest";

/**
 * The browser's tabs, run for real: `web-views.ts` itself, in Electron, against pages served on
 * loopback.
 *
 * Everything else in `web-views.test.ts` is arithmetic, because this file is Electron end to end.
 * Tabs are not arithmetic — they are which view is in front, what a `target=_blank` link does,
 * what closing the front tab brings forward — and the only honest test of that is to open real
 * views and click real links. One Electron launch through `scripts/views-harness.js`; skipped
 * where there is no Electron binary to launch.
 */

const root = join(__dirname, "../..");
const electron = (() => {
  try {
    return join(root, "node_modules/electron/dist", readFileSync(join(root, "node_modules/electron/path.txt"), "utf8"));
  } catch {
    return "";
  }
})();

const CASES: Record<string, string> = {
  aClickThatLoadsNothingAnswersAtOnce: `
    await views.navigate({ owner: "c" }, page("/toggle"));
    const started = Date.now();
    await views.click({ owner: "c" }, { text: "Toggle" });
    const took = Date.now() - started;
    const read = await views.read({ owner: "c" });
    return { took, text: read.text };`,
  aClickWaitsForTheFetchItStarted: `
    await views.navigate({ owner: "c" }, page("/fetching"));
    const started = Date.now();
    await views.click({ owner: "c" }, { text: "Save" });
    const took = Date.now() - started;
    const read = await views.read({ owner: "c" });
    return { took, text: read.text };`,
  aReadOfASettledPageDoesNotSleep: `
    await views.navigate({ owner: "c" }, page("/two"));
    await wait(600);
    const started = Date.now();
    await views.read({ owner: "c" });
    return Date.now() - started;`,
  theListComesOnceAndThenSaysUnchanged: `
    await views.navigate({ owner: "c" }, page("/form"));
    const first = await views.elementsFor({ owner: "c" });
    const again = await views.elementsFor({ owner: "c" });
    const asked = await views.elementsFor({ owner: "c" }, true);
    return { first: first.elements, again: again.elements, asked: asked.elements };`,
  aRefIsClickedAndRecordedByWhatItIs: `
    await views.navigate({ owner: "c" }, page("/form"));
    const list = (await views.elementsFor({ owner: "c" })).elements;
    const ref = (name) => list.split("\\n").find((line) => line.includes('"' + name + '"')).split(" ")[0];
    await views.type({ owner: "c" }, "saif@example.com", "", ref("Work email"));
    const clicked = await views.click({ owner: "c" }, { ref: ref("Send") });
    const came = await views.waitFor({ owner: "c" }, { text: "Thanks, we got it" });
    return { clicked: clicked.clicked, came: came.found, steps: views.steps({ owner: "c" }).steps };`,
  aRefFromTheLastPageIsRefused: `
    await views.navigate({ owner: "c" }, page("/form"));
    const list = (await views.elementsFor({ owner: "c" })).elements;
    const old = list.split("\\n").find((line) => line.includes('"Send"')).split(" ")[0];
    await views.navigate({ owner: "c" }, page("/"));
    try { await views.click({ owner: "c" }, { ref: old }); return "clicked"; } catch (e) { return e.message; }`,
  opensOneTab: `
    const first = await views.navigate({ owner: "c" }, page("/"));
    return { tab: first.tab, tabs: first.tabs.map((t) => t.title) };`,
  aNewTabLinkOpensATab: `
    await views.navigate({ owner: "c" }, page("/"));
    const clicked = await views.click({ owner: "c" }, { text: "Two" });
    const read = await views.read({ owner: "c" });
    return { clicked: clicked.clicked, tab: clicked.tab, titles: clicked.tabs.map((t) => t.title), text: read.text };`,
  anOrdinaryLinkStaysInItsTab: `
    await views.navigate({ owner: "c" }, page("/"));
    const clicked = await views.click({ owner: "c" }, { text: "Three" });
    return { tabs: clicked.tabs.length, title: clicked.title };`,
  switchingAndClosing: `
    await views.navigate({ owner: "c" }, page("/"));
    await views.navigate({ owner: "c" }, page("/two"), { newTab: true });
    await views.navigate({ owner: "c" }, page("/three"), { newTab: true });
    const back = views.switchTab({ owner: "c" }, "t1");
    const read = await views.read({ owner: "c" });
    const closed = views.closeTab({ owner: "c" }, "t1");
    const last = views.closeTab({ owner: "c" });
    return {
      back: back.tab,
      read: read.title,
      afterClosingT1: closed.tab,
      order: closed.tabs.map((t) => t.id),
      afterClosingTheFront: last.tab,
      left: last.tabs.map((t) => t.id),
    };`,
  closingTheLastTabLeavesItEmpty: `
    await views.navigate({ owner: "c" }, page("/"));
    const empty = views.closeTab({ owner: "c" });
    let refused = "";
    try { await views.read({ owner: "c" }); } catch (e) { refused = e.message; }
    return { tabs: empty.tabs.length, tab: empty.tab, refused };`,
  anUnknownTabIsRefusedWithTheList: `
    await views.navigate({ owner: "c" }, page("/"));
    try { views.switchTab({ owner: "c" }, "t9"); return "switched"; } catch (e) { return e.message; }`,
  conversationsKeepTheirOwnTabs: `
    await views.navigate({ owner: "a" }, page("/"));
    await views.navigate({ owner: "b" }, page("/two"));
    await views.navigate({ owner: "b" }, page("/three"), { newTab: true });
    return { a: views.status({ owner: "a" }).tabs.length, b: views.status({ owner: "b" }).tabs.length };`,
  problemsOutOfSight: `
    await views.navigate({ owner: "c" }, page("/broken"));
    await wait(800);
    const first = views.problems({ owner: "c" });
    const again = views.problems({ owner: "c" });
    const all = views.problems({ owner: "c" }, true);
    return { first, again, all: all.length };`,
  waitingForAnAnswer: `
    await views.navigate({ owner: "c" }, page("/slow"));
    const early = await views.read({ owner: "c" });
    const came = await views.waitFor({ owner: "c" }, { text: "order placed" });
    const gone = await views.waitFor({ owner: "c" }, { text: "working…", gone: true });
    return { early: early.text.trim(), came: [came.found, came.waited], gone: gone.found };`,
  waitingForSomethingThatNeverComes: `
    await views.navigate({ owner: "c" }, page("/three"));
    const started = Date.now();
    const miss = await views.waitFor({ owner: "c" }, { url: "/paid" });
    return { found: miss.found, waited: miss.waited, took: Date.now() - started };`,
  aPrivateTabHasItsOwnCookies: `
    await views.navigate({ owner: "c" }, page("/login"));
    await views.navigate({ owner: "c" }, page("/whoami"));
    const mine = await views.read({ owner: "c" });
    const opened = await views.navigate({ owner: "c" }, page("/whoami"), { private: true });
    const theirs = await views.read({ owner: "c" });
    return {
      mine: mine.text.trim(),
      theirs: theirs.text.trim(),
      privateFlag: opened.tabs.map((t) => t.private),
    };`,
  aFlowIsRecorded: `
    await views.navigate({ owner: "c" }, page("/form"));
    await views.type({ owner: "c" }, "saif@example.com", "Work email");
    await views.click({ owner: "c" }, { text: "Send" });
    await views.waitFor({ owner: "c" }, { text: "Thanks, we got it" });
    return views.steps({ owner: "c" });`,
  aHiddenTabCanBePictured: `
    await views.navigate({ owner: "c" }, page("/red"));
    const shot = await views.shot({ owner: "c" });
    return { width: shot.width, height: shot.height, png: shot.png.length };`,
  trustedInput: `
    const at = { owner: "ti" };
    await views.navigate(at, page("/trusted"));
    await wait(300);
    const clicked = await views.click(at, { text: "Press me" });
    await views.click(at, { text: "Press me", count: 2 });
    await views.click(at, { text: "Press me", button: "right" });
    const hovered = await views.hover(at, { text: "Hover me" });
    const menu = await views.evaluate(at, "getComputedStyle(document.getElementById('menu')).display");
    await views.click(at, { selector: "#k" });
    const keyed = await views.press(at, "Control+Shift+K");
    const tabbed = await views.press(at, "Tab");
    await views.type(at, "abc", "Search", "", true);
    const inputs = await views.evaluate(at, "window.inputs");
    const events = await views.evaluate(at, "events");
    return { clicked: clicked.clicked, hovered: hovered.hovered, menu: menu.value, keyed: keyed.did, tabbed: tabbed.did, inputs: inputs.value, events: JSON.parse(events.value) };`,
  aDialogIsSaidAndAnswered: `
    const at = { owner: "dl" };
    await views.navigate(at, page("/trusted"));
    await views.click(at, { text: "Delete" });
    const first = views.takeDialogs(at);
    const r1 = await views.evaluate(at, "window.answer");
    const armed = await views.answerDialog(at, true);
    await views.click(at, { text: "Delete" });
    const second = views.takeDialogs(at);
    const r2 = await views.evaluate(at, "window.answer");
    await views.answerDialog(at, true, "Bob");
    await views.click(at, { text: "Name me" });
    const third = views.takeDialogs(at);
    const r3 = await views.evaluate(at, "window.named");
    return { first, r1: r1.value, armed: armed.answered, second, r2: r2.value, third, r3: r3.value, open: views.dialogOf(at) };`,
  jsConsoleAndNetwork: `
    const at = { owner: "js" };
    await views.navigate(at, page("/trusted"));
    await wait(500);
    const title = await views.evaluate(at, "document.title");
    const awaited = await views.evaluate(at, "await new Promise((r) => setTimeout(() => r(7), 50))");
    let threw = "";
    try { await views.evaluate(at, "nope.nothing"); } catch (problem) { threw = problem.message; }
    const list = await views.elementsFor(at, true, "T");
    const ref = list.elements.split("\\n").find((line) => line.includes('"Press me"')).split(" ")[0];
    const viaRef = await views.evaluate(at, "(el) => el.id", ref);
    const logged = views.consoleOf(at, { all: true });
    const net = views.networkOf(at, {});
    const line = net.requests.split("\\n").find((one) => one.includes("/api/data"));
    const detail = line ? await views.requestOf(at, line.split(" ")[0]) : { request: "" };
    return { title: title.value, awaited: awaited.value, threw, viaRef: viaRef.value, logged: logged.console, net: net.requests, detail: detail.request };`,
  emulateUploadDragWhole: `
    const at = { owner: "em" };
    await views.navigate(at, page("/trusted"));
    const style = "getComputedStyle(document.getElementById('scheme'), '::after').content";
    // Light first: the machine running this may itself be in dark mode.
    await views.emulate(at, { color_scheme: "light" });
    const before = await views.evaluate(at, style);
    const em = await views.emulate(at, { color_scheme: "dark" });
    const dark = await views.evaluate(at, style);
    const file = userData + "/hello.txt";
    fs.writeFileSync(file, "hi");
    const viaButton = await views.upload(at, { text: "Attach" }, [file]);
    // A second file: setting the same file again changes nothing, so the page hears nothing.
    const second = userData + "/second.txt";
    fs.writeFileSync(second, "again");
    const direct = await views.upload(at, {}, [second]);
    const dragged = await views.drag(at, { text: "Drag source" }, { text: "Drop here" });
    const events = await views.evaluate(at, "events");
    await views.navigate(at, page("/tall"));
    const whole = await views.lookWhole(at);
    const printed = await views.pdf(at);
    const picture = whole.pictures[0];
    return { before: before.value, em: em.emulating, dark: dark.value, viaButton: viaButton.uploaded, direct: direct.uploaded, dragged: dragged.dragged, events: JSON.parse(events.value), whole: [picture.width, picture.height, picture.png.length], pdf: printed.bytes };`,
  aScaledPageIsClickedWhereItIsDrawn: `
    window.setOpacity(0);
    window.showInactive();
    const at = { owner: "sc" };
    await views.navigate(at, page("/trusted"));
    views.place(at, { x: 0, y: 0, width: 500, height: 400 });
    await views.resize(at, { preset: "desktop" });
    await wait(300);
    const clicked = await views.click(at, { text: "Press me" });
    const events = await views.evaluate(at, "events");
    views.hide(at);
    window.hide();
    return { clicked: clicked.clicked, events: JSON.parse(events.value) };`,
  anUnsavedGuardDoesNotStrandHim: `
    const at = { owner: "ul" };
    await views.navigate(at, page("/editor"));
    await views.click(at, { selector: "textarea" });
    await views.type(at, "half a thought", "Draft");
    await views.navigate(at, page("/two"));
    await wait(300);
    return { url: views.status(at).url, said: views.problems(at) };`,
  pageToolsAreListedAndCalled: `
    const at = { owner: "mcp" };
    await views.navigate(at, page("/tools"));
    const listed = (await views.webmcp(at)).tools;
    const called = (await views.webmcp(at, "add_to_cart", { item: "tea" })).tools;
    const total = (await views.webmcp(at, "cart_total")).tools;
    const cart = (await views.read(at)).text;
    let missing = "";
    try { await views.webmcp(at, "nope"); } catch (problem) { missing = problem.message; }
    return { listed, called, total, cart, missing };`,
  aRecordingKeepsFrames: `
    const at = { owner: "rc" };
    await views.navigate(at, page("/toggle"));
    await views.record(at, "start");
    await views.click(at, { text: "Toggle" });
    await views.recordFrame(at, 'click "Toggle"');
    const done = await views.record(at, "stop");
    const files = fs.readdirSync(done.dir).sort();
    const first = nativeImage.createFromPath(done.dir + "/" + files[0]).getSize();
    const caption = await views.evaluate(at, "!!document.getElementById('__kith-caption')");
    return { frames: done.frames, files, width: first.width, caption: caption.value };`,
  aPageIsTimed: `
    const at = { owner: "pf" };
    await views.navigate(at, page("/busy"));
    return (await views.perf(at)).perf;`,
  anAccessibilityAudit: `
    const at = { owner: "ax" };
    await views.navigate(at, page("/a11y"));
    return (await views.audit(at)).audit;`,
  aLookCanCarryItsRefs: `
    const at = { owner: "lb" };
    await views.navigate(at, page("/many"));
    const plain = (await views.lookAt(at, { turn: "L" })).pictures[0];
    const marked = (await views.lookAt(at, { labels: true, turn: "L" })).pictures[0];
    const leftover = await views.evaluate(at, "!!document.getElementById('__kith-labels')");
    const a = nativeImage.createFromBuffer(Buffer.from(plain.png, "base64")).toBitmap();
    const b = nativeImage.createFromBuffer(Buffer.from(marked.png, "base64")).toBitmap();
    let differ = 0;
    for (let i = 0; i < Math.min(a.length, b.length); i += 4) if (a[i] !== b[i] || a[i + 1] !== b[i + 1] || a[i + 2] !== b[i + 2]) differ += 1;
    return { note: marked.note, differ, leftover: leftover.value };`,
  answersAreMocked: `
    const at = { owner: "mk" };
    await views.navigate(at, page("/orders"));
    await wait(300);
    const real = (await views.read(at)).text;
    await views.mockOf(at, { url: "/api/orders-list", status: 500, text: '{"error":"down"}' });
    await views.reload(at);
    await wait(400);
    const broken = (await views.read(at)).text;
    await views.mockOf(at, { action: "clear" });
    await views.mockOf(at, { url: "/api/orders-list", status: 0 });
    await views.reload(at);
    await wait(400);
    const failed = (await views.read(at)).text;
    const listed = (await views.mockOf(at, { action: "list" })).mocks;
    await views.mockOf(at, { action: "clear" });
    await views.reload(at);
    await wait(400);
    const back = (await views.read(at)).text;
    return { real, broken, failed, listed, back };`,
  placeLanguageAndTime: `
    const at = { owner: "geo" };
    await views.navigate(at, page("/two"));
    const said = await views.emulate(at, { geolocation: "35.6762,139.6503", locale: "ja-JP", timezone: "Asia/Tokyo" });
    const where = await views.evaluate(at, "await new Promise((ok) => navigator.geolocation.getCurrentPosition((p) => ok([p.coords.latitude, p.coords.longitude]), (e) => ok('error ' + e.message)))");
    const zone = await views.evaluate(at, "Intl.DateTimeFormat().resolvedOptions().timeZone");
    const lang = await views.evaluate(at, "new Intl.NumberFormat().resolvedOptions().locale");
    await views.emulate(at, { reset: true });
    const after = await views.evaluate(at, "await new Promise((ok) => navigator.geolocation.getCurrentPosition(() => ok('allowed'), (e) => ok('refused')))");
    return { said: said.emulating, where: where.value, zone: zone.value, lang: lang.value, after: after.value };`,
  storageIsReadSavedClearedAndRestored: `
    const at = { owner: "st" };
    await views.navigate(at, page("/login"));
    await views.storageOf(at, { action: "set", name: "theme", text: "dark" });
    await views.storageOf(at, { action: "set", name: "authToken", text: "s3cret" });
    const listed = (await views.storageOf(at, { action: "list" })).storage;
    const saved = await views.storageOf(at, { action: "save" });
    await views.storageOf(at, { action: "clear" });
    await views.navigate(at, page("/whoami"));
    const cleared = (await views.read(at)).text;
    await views.storageOf(at, { action: "load", state: saved.state });
    await views.navigate(at, page("/whoami"));
    const restored = (await views.read(at)).text;
    const theme = await views.evaluate(at, "localStorage.getItem('theme')");
    return { listed, state: JSON.parse(saved.state), cleared, restored, theme: theme.value };`,
  downloadsAreHeldAndInstallersRefused: `
    const at = { owner: "dn" };
    await views.navigate(at, page("/files"));
    await views.click(at, { text: "Report" });
    await wait(800);
    const fresh = views.newDownloads(at);
    const listed = views.downloadsOf(at);
    const held = views.downloadsOf(at, "d1").download;
    const body = fs.readFileSync(held.path, "utf8");
    await views.click(at, { text: "Installer" });
    await wait(800);
    const refused = views.status(at).failure;
    return { fresh, listed: listed.downloads, name: held.name, state: held.state, body, refused, again: views.newDownloads(at) };`,
  aClosedWindowsPaneCanBePictured: `
    // The pane is showing the tab, then the window is closed (hidden) and the page moves on:
    // the state most failed pictures were taken in, overnight with the window shut.
    window.setOpacity(0);
    window.showInactive();
    await views.navigate({ owner: "w" }, page("/red"));
    views.place({ owner: "w" }, { x: 0, y: 0, width: 400, height: 300 });
    await wait(400);
    window.hide();
    await wait(400);
    await views.navigate({ owner: "w" }, page("/two"));
    let shot = null;
    let error = "";
    try { shot = await views.shot({ owner: "w" }); } catch (problem) { error = problem.message; }
    return { error, png: shot ? shot.png.length : 0 };`,
  aPaneKeepsAPictureOfItsPage: `
    // On screen for real — shown, but invisible — so the pane's surface has something to copy.
    window.setOpacity(0);
    window.showInactive();
    await views.navigate({ owner: "c" }, page("/red"));
    views.place({ owner: "c" }, { x: 20, y: 30, width: 400, height: 300 });
    await wait(1500);
    const seq = views.status({ owner: "c" }).frame;
    const frame = views.frame({ owner: "c" });
    await wait(1200);
    const unchanged = views.status({ owner: "c" }).frame;
    views.hide({ owner: "c" });
    const kept = views.frame({ owner: "c" });
    window.hide();
    const pixel = frame ? nativeImage.createFromDataURL(frame.snapshot).toBitmap() : null;
    return {
      seq,
      same: !!frame && frame.seq === seq,
      at: frame ? [frame.x, frame.y, frame.width, frame.height] : null,
      // BGRA: a red page is a picture whose first pixel is red.
      red: pixel ? [pixel[2] > 200, pixel[1] < 60, pixel[0] < 60] : null,
      unchanged: unchanged === seq,
      kept: !!kept && kept.seq === seq,
    };`,
  aBlankTabFromThePlus: `
    await views.navigate({ owner: "c" }, page("/"));
    const plus = await views.newTab({ owner: "c" });
    return { tab: plus.tab, tabs: plus.tabs.length, url: plus.url };`,
  aListThatBarelyChangedIsItsChanges: `
    const at = { owner: "c" };
    await views.navigate(at, page("/many"));
    const first = (await views.elementsFor(at, false, "T1")).elements;
    await views.type(at, "saif@example.com", "Note");
    const after = (await views.elementsFor(at, false, "T1")).elements;
    const nextTurn = (await views.elementsFor(at, false, "T2")).elements;
    const same = (await views.elementsFor(at, false, "T2")).elements;
    return { first, after, nextTurn, same };`,
  aSecondLookIsASentence: `
    const at = { owner: "c" };
    await views.navigate(at, page("/swatch"));
    const first = (await views.lookAt(at, { turn: "T1" })).pictures[0];
    const again = (await views.lookAt(at, { turn: "T1" })).pictures[0];
    await views.click(at, { text: "Mark" });
    const part = (await views.lookAt(at, { turn: "T1" })).pictures[0];
    await views.click(at, { text: "Mark" });
    const whole = (await views.lookAt(at, { turn: "T1", whole: true })).pictures[0];
    const otherTurn = (await views.lookAt(at, { turn: "T2" })).pictures[0];
    const brief = (one) => ({ png: one.png.length, width: one.width, height: one.height, same: one.same || "", changed: one.changed || "" });
    return { first: brief(first), again: brief(again), part: brief(part), whole: brief(whole), otherTurn: brief(otherTurn) };`,
  severalSizesInOneLook: `
    const at = { owner: "c" };
    await views.navigate(at, page("/red"));
    const got = await views.lookAt(at, { sizes: ["phone", "1440x900"] });
    let refused = "";
    try { await views.lookAt(at, { sizes: ["watch"] }); } catch (error) { refused = error.message; }
    return {
      sizes: got.pictures.map((one) => one.size),
      widths: got.pictures.map((one) => one.width),
      viewport: got.viewport,
      refused,
    };`,
  anEditTheAppPickedUp: `
    const at = { owner: "c" };
    await views.navigate(at, page("/hot"));
    await views.elementsFor(at, false, "T1");
    const since = Date.now();
    const reacted = await views.afterEdit(at, since);
    const list = (await views.elementsFor(at, false, "T1")).elements;
    return { reacted: reacted.reacted, took: reacted.took, list };`,
  anEditThatReloadedThePage: `
    const at = { owner: "c" };
    await views.navigate(at, page("/reloads"));
    const reacted = await views.afterEdit(at, Date.now());
    return { reacted: reacted.reacted };`,
  anEditThePageIgnored: `
    const at = { owner: "c" };
    await views.navigate(at, page("/two"));
    const started = Date.now();
    const reacted = await views.afterEdit(at, started);
    return { reacted: reacted.reacted, took: Date.now() - started };`,
  aLoginKeepsItsSignInAndUsesItAgain: `
    const at = { owner: "c" };
    const first = await views.navigate(at, page("/app"), { login: "admin" });
    await views.type(at, "saif@example.com", "Work email");
    await views.type(at, "wrong", "Password");
    const missed = await views.click(at, { text: "Sign in" });
    await views.type(at, "pw", "Password");
    const kept = await views.click(at, { text: "Sign in" });
    const file = fs.readFileSync(userData + "/browser-sign-ins.json", "utf8");
    const ownJar = await session.fromPartition("persist:kith-plugin-browser").cookies.get({ name: "who" });
    // The session runs out: the jar is emptied, and the next open lands on the form again.
    await session.fromPartition("persist:kith-login-admin").clearStorageData();
    const again = await views.navigate(at, page("/app"), { login: "admin" });
    const read = await views.read(at);
    const tabs = again.tabs.map((tab) => ({ id: tab.id, login: tab.login }));
    // It runs out again mid-work: the next click lands on the form, and signs itself back in.
    await session.fromPartition("persist:kith-login-admin").clearStorageData();
    const landed = await views.click(at, { text: "Refresh" });
    const landedText = (await views.read(at)).text;
    // A sign-out is the form on purpose: it stays signed out.
    const out = await views.click(at, { text: "Log out" });
    // Signed in by hand again after that: what is kept is this sign-in alone, not everything
    // the tab has done since it opened — and it still works.
    await views.type(at, "saif@example.com", "Work email");
    await views.type(at, "pw", "Password");
    const rekept = await views.click(at, { text: "Sign in" });
    const keptSteps = JSON.parse(fs.readFileSync(userData + "/browser-sign-ins.json", "utf8")).signIns[0].steps.map((one) => one.kind);
    await session.fromPartition("persist:kith-login-admin").clearStorageData();
    const third = await views.navigate(at, page("/app"), { login: "admin" });
    return {
      rekept: rekept.signed_in || "",
      keptSteps,
      third: third.signed_in || "",
      landed: landed.signed_in || "",
      landedText,
      out: out.signed_in || "",
      outUrl: out.url,
      first: first.signed_in || "",
      missed: missed.signed_in || "",
      kept: kept.signed_in || "",
      sealed: !file.includes('"pw"') && file.includes('"sealed"') && file.includes('"saif@example.com"'),
      ownJar: ownJar.length,
      again: again.signed_in || "",
      text: read.text,
      tabs,
    };`,
};

let results: Record<string, unknown> = {};
let scratch = "";

describe.skipIf(!electron || !existsSync(electron))("the browser's tabs, in real Electron", () => {
  beforeAll(() => {
    scratch = mkdtempSync(join(tmpdir(), "kith-views-"));
    const built = join(scratch, "src");
    // The three modules `web-views` needs, as CommonJS, and a placeholder where the app's window
    // module sits — the harness answers for it, but the path has to resolve.
    for (const [from, to] of [
      ["web/web-views.ts", "web/web-views.js"],
      ["web/cdp.ts", "web/cdp.js"],
      ["web/page-scripts.ts", "web/page-scripts.js"],
      ["web/sign-ins.ts", "web/sign-ins.js"],
      ["web/source-maps.ts", "web/source-maps.js"],
      ["config.ts", "config.js"],
    ] as const) {
      const source = readFileSync(join(root, "src", from), "utf8");
      const out = ts.transpileModule(source, {
        compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022, esModuleInterop: true },
      });
      mkdirSync(join(built, to, ".."), { recursive: true });
      writeFileSync(join(built, to), out.outputText);
    }
    mkdirSync(join(built, "window"), { recursive: true });
    writeFileSync(join(built, "window", "window.js"), "exports.getMainWindow = () => null;");
    writeFileSync(join(scratch, "job.json"), JSON.stringify({ dir: built, cases: CASES }));
    const env = { ...process.env };
    delete env.ELECTRON_RUN_AS_NODE;
    execFileSync(
      electron,
      [join(root, "scripts/views-harness.js"), join(scratch, "job.json"), join(scratch, "results.json")],
      { env, timeout: 240_000, stdio: "ignore" },
    );
    results = JSON.parse(readFileSync(join(scratch, "results.json"), "utf8")) as Record<string, unknown>;
  }, 270_000);

  afterAll(() => {
    if (scratch) rmSync(scratch, { recursive: true, force: true });
  });

  const result = <T,>(name: string): T => {
    const got = results[name] as { harnessError?: string } | undefined;
    expect(got?.harnessError, `${name} did not run`).toBeUndefined();
    return got as T;
  };

  describe("answering as soon as the page has", () => {
    it("answers a click that loads nothing in a fraction of the old flat 1.66s", () => {
      const got = result<{ took: number; text: string }>("aClickThatLoadsNothingAnswersAtOnce");
      expect(got.text).toContain("open");
      expect(got.took).toBeLessThan(700);
    });

    it("waits for the fetch a click started, so the answer is about the page it made", () => {
      const got = result<{ took: number; text: string }>("aClickWaitsForTheFetchItStarted");
      expect(got.text).toContain("Saved");
      expect(got.took).toBeGreaterThanOrEqual(600);
      expect(got.took).toBeLessThan(1_650);
    });

    it("reads a page that settled a while ago without sleeping first", () => {
      expect(result<number>("aReadOfASettledPageDoesNotSleep")).toBeLessThan(200);
    });
  });

  describe("the element list on answers", () => {
    it("is given in full, then said to be unchanged, and in full again when asked", () => {
      const got = result<{ first: string; again: string; asked: string }>("theListComesOnceAndThenSaysUnchanged");
      expect(got.first).toMatch(/^e\d+ textbox "Work email"$/m);
      expect(got.first).toMatch(/^e\d+ button "Send"$/m);
      expect(got.again).toMatch(/^unchanged/);
      expect(got.asked).toBe(got.first);
    });

    it("types and clicks by ref, and records the flow by label and role for a saved test", () => {
      const got = result<{ clicked: string; came: boolean; steps: Record<string, unknown>[] }>("aRefIsClickedAndRecordedByWhatItIs");
      expect(got.clicked).toBe("Send");
      expect(got.came).toBe(true);
      expect(got.steps.slice(1, 3)).toEqual([
        expect.objectContaining({ kind: "fill", by: "label", key: "Work email", text: "saif@example.com", secret: false }),
        expect.objectContaining({ kind: "click", role: "button", name: "Send", selector: "" }),
      ]);
    });

    it("refuses a ref from the page before, with what is on the page now", () => {
      const said = result<string>("aRefFromTheLastPageIsRefused");
      expect(said).toContain("not a ref on this page");
      expect(said).toMatch(/What is there now:\ne\d+ link "Two"/);
    });
  });

  it("opens a page in one tab", () => {
    expect(result("opensOneTab")).toEqual({ tab: "t1", tabs: ["One"] });
  });

  it("opens a target=_blank link in a new tab in front, and says so", () => {
    /* It used to replace the page the link was on — the page anybody opening a link in a new tab
       meant to keep — and a click that opened a tab read as a click that did nothing. */
    const got = result<{ clicked: string; tab: string; titles: string[]; text: string }>("aNewTabLinkOpensATab");
    expect(got.titles).toEqual(["One", "Two"]);
    expect(got.tab).toBe("t2");
    expect(got.clicked).toContain("opened in a new tab, t2");
    expect(got.text).toContain("the second page");
  });

  it("keeps an ordinary link in its own tab", () => {
    expect(result("anOrdinaryLinkStaysInItsTab")).toEqual({ tabs: 1, title: "Three" });
  });

  it("switches to a tab by id, and brings the neighbour forward when the front one closes", () => {
    expect(result("switchingAndClosing")).toEqual({
      back: "t1",
      read: "One",
      // t1 was in front and sat first, so the tab to its right comes forward.
      afterClosingT1: "t2",
      order: ["t2", "t3"],
      // Then t2 is in front, and closing it brings t3 — to its right — forward.
      afterClosingTheFront: "t3",
      left: ["t3"],
    });
  });

  it("leaves the browser empty when the last tab closes, and says a page has to be opened", () => {
    const got = result<{ tabs: number; tab: string; refused: string }>("closingTheLastTabLeavesItEmpty");
    expect(got.tabs).toBe(0);
    expect(got.tab).toBe("");
    expect(got.refused).toContain("`open` a page first");
  });

  it("refuses a tab that does not exist, naming the ones that do", () => {
    const said = result<string>("anUnknownTabIsRefusedWithTheList");
    expect(said).toContain("There is no tab t9");
    expect(said).toContain("t1 (One)");
  });

  it("gives each conversation its own tabs", () => {
    expect(result("conversationsKeepTheirOwnTabs")).toEqual({ a: 1, b: 2 });
  });

  it("reports console errors, uncaught exceptions and failed requests once each", () => {
    const got = result<{ first: string[]; again: string[]; all: number }>("problemsOutOfSight");
    const said = got.first.join("\n");
    expect(said).toContain("the cart did not load");
    expect(said).toContain("Cannot read properties of null");
    expect(said).toMatch(/POST .*\/api\/orders → 500/);
    expect(said).toMatch(/GET .*\/missing\.json → 404/);
    expect(said).not.toContain("favicon");
    expect(got.again).toEqual([]);
    expect(got.all).toBe(got.first.length);
  });

  it("waits for what should appear, and for what should go", () => {
    const got = result<{ early: string; came: [boolean, string]; gone: boolean }>("waitingForAnAnswer");
    expect(got.early).toBe("working…");
    expect(got.came[0]).toBe(true);
    expect(got.came[1]).toMatch(/appeared after \d+\.\ds/);
    expect(got.gone).toBe(true);
  });

  it("says so when it never comes, as an answer and not an error", () => {
    const got = result<{ found: boolean; waited: string; took: number }>("waitingForSomethingThatNeverComes");
    expect(got.found).toBe(false);
    expect(got.waited).toContain("did not come up within 15s");
    expect(got.took).toBeGreaterThanOrEqual(15_000);
  });

  it("gives a private tab its own empty cookie jar", () => {
    const got = result<{ mine: string; theirs: string; privateFlag: boolean[] }>("aPrivateTabHasItsOwnCookies");
    expect(got.mine).toBe("session=abc");
    expect(got.theirs).toBe("nobody");
    expect(got.privateFlag).toEqual([false, true]);
  });

  it("records a flow the way a test would find its way through it", () => {
    const got = result<{ steps: Record<string, unknown>[] }>("aFlowIsRecorded");
    expect(got.steps.map((one) => one.kind)).toEqual(["goto", "fill", "click", "wait"]);
    expect(got.steps[1]).toMatchObject({ by: "label", key: "Work email", text: "saif@example.com" });
    expect(got.steps[2]).toMatchObject({ role: "button", name: "Send" });
    expect(got.steps[3]).toMatchObject({ text: "Thanks, we got it", gone: false });
  });

  it("takes a real picture of a tab no pane is showing", () => {
    /* A hidden view has no surface to copy, which made `look` the one act that needed the tab on
       screen. It is lent to an invisible stage for the capture instead. */
    const got = result<{ width: number; height: number; png: number }>("aHiddenTabCanBePictured");
    expect(got.width).toBeGreaterThan(0);
    expect(got.png).toBeGreaterThan(100);
  });

  describe("driven through the DevTools protocol", () => {
    it("clicks, double-clicks, right-clicks, hovers and presses keys as trusted input", () => {
      const got = result<{ clicked: string; hovered: string; menu: string; keyed: string; tabbed: string; inputs: string; events: string[] }>("trustedInput");
      expect(got.clicked).toBe("Press me");
      expect(got.events).toContain("click:true:1");
      expect(got.events).toContain("dbl");
      expect(got.events).toContain("ctx");
      expect(got.events).toContain("enter:true");
      // A real hover applies :hover — a dispatched mouseover never did.
      expect(got.menu).toBe('"block"');
      expect(got.events).toContain("key:K:true:true:true");
      expect(got.keyed).toBe("Control+Shift+K reached the page on Keys; nothing it shows in a field, focus, address or scroll changed (a page drawing on a canvas may still have reacted — `look` to see)");
      // A real Tab moves focus by itself; the answer says where it went.
      expect(got.tabbed).toContain("moved focus to Search");
      // `slowly`: one input event a key.
      expect(got.inputs).toBe("3");
    });

    it("answers a dialog it caused in the page, Cancel unless an answer was armed, and says so", () => {
      /* Not with Page.handleJavaScriptDialog: Electron puts a native box on screen for every page
         dialog, even a hidden tab's, and answering over the protocol left that box up, orphaned. */
      const got = result<{ first: string[]; r1: string; armed: string; second: string[]; r2: string; third: string[]; r3: string; open: unknown }>("aDialogIsSaidAndAnswered");
      expect(got.first).toEqual(['the page asked confirm("Delete it?"), answered Cancel — to answer OK, call dialog(accept: true) before the act that opens it']);
      expect(got.r1).toBe("false");
      expect(got.armed).toBe("the next dialog the page opens will be answered OK");
      expect(got.second).toEqual(['the page asked confirm("Delete it?"), answered OK as you armed it']);
      expect(got.r2).toBe("true");
      expect(got.third).toEqual(['the page asked prompt("Your name?"), answered OK with "Bob" as you armed it']);
      expect(got.r3).toBe('"Bob"');
      expect(got.open).toBeNull();
    });

    it("runs JavaScript in the page, with await and with an element by ref, and reads the console and network", () => {
      const got = result<{ title: string; awaited: string; threw: string; viaRef: string; logged: string; net: string; detail: string }>("jsConsoleAndNetwork");
      expect(got.title).toBe('"Trusted"');
      expect(got.awaited).toBe("7");
      expect(got.threw).toContain("nope is not defined");
      expect(got.viaRef).toBe('"b"');
      expect(got.logged).toContain("[log] page ready 42");
      expect(got.net).toMatch(/r\d+ GET 200 fetch .*\/api\/data/);
      expect(got.detail).toContain('{"n": 5}');
    });

    it("emulates dark mode, uploads through a button or a hidden input, drags natively, and pictures and prints a whole page", () => {
      const got = result<{ before: string; em: string; dark: string; viaButton: string; direct: string; dragged: string; events: string[]; whole: number[]; pdf: number }>("emulateUploadDragWhole");
      expect(got.before).toBe('"\\"light\\""');
      expect(got.em).toBe("dark color scheme");
      expect(got.dark).toBe('"\\"dark\\""');
      expect(got.viaButton).toBe("hello.txt into Attach");
      expect(got.direct).toBe("second.txt into the file input");
      expect(got.events).toContain("file:hello.txt");
      expect(got.events).toContain("file:second.txt");
      expect(got.events).toContain("drop:moved");
      expect(got.whole[1]).toBeGreaterThanOrEqual(3000);
      expect(got.whole[2]).toBeGreaterThan(1000);
      expect(got.pdf).toBeGreaterThan(1000);
    });

    it("clicks a page laid out wider than its pane where the page says the thing is", () => {
      const got = result<{ clicked: string; events: string[] }>("aScaledPageIsClickedWhereItIsDrawn");
      expect(got.clicked).toBe("Press me");
      expect(got.events).toContain("click:true:1");
    });
  });

  it("leaves a page that guards unsaved changes when Kith navigates, and says the page asked", () => {
    /* Real input arms beforeunload, and Electron cancels the navigation silently by default — an
       \`open\` away from an editor he had typed in went nowhere and said nothing. */
    const got = result<{ url: string; said: string[] }>("anUnsavedGuardDoesNotStrandHim");
    expect(got.url).toMatch(/\/two$/);
    expect(got.said).toContain("the page warned about unsaved changes when it was left; it was left anyway");
  });

  it("lists the WebMCP tools a page registers, the current way and the old, and calls them", () => {
    const got = result<{ listed: string; called: string; total: string; cart: string; missing: string }>("pageToolsAreListedAndCalled");
    expect(got.listed).toContain("add_to_cart — Add an item to the cart");
    expect(got.listed).toContain('input: {"type":"object","properties":{"item":{"type":"string"}},"required":["item"]}');
    expect(got.listed).toContain("cart_total — The total");
    expect(got.listed).not.toContain("old_tool");
    expect(got.called).toBe("add_to_cart answered:\nadded tea");
    expect(got.total).toBe("cart_total answered:\n42");
    expect(got.cart).toContain("1 items: tea");
    expect(got.missing).toContain("the page offers no tool called nope");
  });

  it("records a frame after each act, captioned, and leaves no caption on the page", () => {
    const got = result<{ frames: number; files: string[]; width: number; caption: string }>("aRecordingKeepsFrames");
    expect(got.frames).toBe(3);
    expect(got.files).toEqual(["frame-0001.png", "frame-0002.png", "frame-0003.png"]);
    expect(got.width).toBeGreaterThan(100);
    expect(got.caption).toBe("false");
  });

  it("times a fresh load: Web Vitals with what the LCP was, long tasks, and what it cost", () => {
    const got = result<string>("aPageIsTimed");
    expect(got).toMatch(/^Web Vitals: LCP \d+ms (good|needs work|poor) \(h1#hero "Big hello"\)/);
    expect(got).toMatch(/TBT \d+ms/);
    expect(got).toMatch(/main thread: [1-9]\d* long tasks?, longest 1\d\dms/);
    expect(got).toMatch(/memory: JS heap [\d.]+(kB|MB), \d+ DOM elements/);
  });

  it("audits a page's accessibility, naming each problem and the element by its ref", () => {
    const got = result<string>("anAccessibilityAudit");
    for (const rule of ["[lang]", "[title]", "[landmark]", "[headings]", "[duplicate-id]", "[image-alt]", "[name]", "[label]", "[contrast]", "[target-size]"]) {
      expect(got, rule).toContain(rule);
    }
    expect(got).toMatch(/\[contrast\] p "Faint text": 1\.\d+:1, needs 4\.5:1/);
    expect(got).toMatch(/\[label\] e\d+ input "Search": a field labelled only by its placeholder/);
    expect(got).toMatch(/\[target-size\] e\d+ button "‹": 16×16px and crowded/);
    expect(got).not.toContain("Fine button");
  });

  it("draws each element's ref on a look when asked, and leaves nothing behind on the page", () => {
    const got = result<{ note: string; differ: number; leftover: string }>("aLookCanCarryItsRefs");
    expect(got.note).toMatch(/^1[01] elements marked with their refs$/);
    expect(got.differ).toBeGreaterThan(500);
    expect(got.leftover).toBe("false");
  });

  it("fakes an API's answer — an error, a failure — and gives the real one back when cleared", () => {
    const got = result<{ real: string; broken: string; failed: string; listed: string; back: string }>("answersAreMocked");
    expect(got.real).toContain("orders: 3");
    expect(got.broken).toContain("error 500");
    expect(got.failed).toContain("network failed");
    expect(got.listed).toMatch(/^m\d+ \*\/api\/orders-list\* → fails — hit 1×$/);
    expect(got.back).toContain("orders: 3");
  });

  it("tells a page it is somewhere else, in another language and time zone, and lets the location go again", () => {
    const got = result<{ said: string; where: string; zone: string; lang: string; after: string }>("placeLanguageAndTime");
    expect(got.said).toBe("located at 35.6762,139.6503, language ja-JP, time zone Asia/Tokyo");
    expect(JSON.parse(got.where)).toEqual([35.6762, 139.6503]);
    expect(got.zone).toBe('"Asia/Tokyo"');
    expect(got.lang).toBe('"ja-JP"');
    expect(got.after).toBe('"refused"');
  });

  it("reads, saves, clears and restores a site's cookies and storage, hiding values that look like logins", () => {
    const got = result<{ listed: string; state: { cookies: { name: string; value: string }[]; origins: { localStorage: { name: string }[] }[] }; cleared: string; restored: string; theme: string }>("storageIsReadSavedClearedAndRestored");
    expect(got.listed).toContain("session = [hidden, 3 chars]");
    expect(got.listed).toContain('theme = "dark"');
    expect(got.listed).toContain("authToken = [hidden, 6 chars]");
    expect(got.state.cookies.map((one) => [one.name, one.value])).toContainEqual(["session", "abc"]);
    expect(got.state.origins[0]?.localStorage.map((one) => one.name)).toEqual(expect.arrayContaining(["theme", "authToken"]));
    expect(got.cleared).toContain("nobody");
    expect(got.restored).toContain("session=abc");
    expect(got.theme).toBe('"dark"');
  });

  it("holds a file Kith downloads until he keeps it, says so once, and refuses installers", () => {
    const got = result<{ fresh: string[]; listed: string; name: string; state: string; body: string; refused: string; again: string[] }>("downloadsAreHeldAndInstallersRefused");
    expect(got.fresh).toHaveLength(1);
    expect(got.fresh[0]).toMatch(/^d1 report\.csv \d+B from 127\.0\.0\.1:\d+\/report\.csv$/);
    expect(got.name).toBe("report.csv");
    expect(got.state).toBe("done");
    expect(got.body).toBe("name,total\nA,1\n");
    expect(got.refused).toContain("setup.dmg is a program or an installer");
    expect(got.again).toEqual([]);
  });

  it("takes a picture of a pane's tab while the window is closed and the page has moved on", () => {
    /* Closing the window hides it and leaves the pane's rectangle set, so the tab counted as on
       screen and was copied directly — and a view that navigated in a hidden window has no
       surface: UnknownVizError, 61 of 65 failed looks. It goes to the stage like any hidden tab. */
    const got = result<{ error: string; png: number }>("aClosedWindowsPaneCanBePictured");
    expect(got.error).toBe("");
    expect(got.png).toBeGreaterThan(100);
  });

  it("keeps a picture of the page on screen, for the pane to show while the view steps aside", () => {
    /* Taken before it is needed, not when: a hide that waited on a capture left the alerts panel
       under the page for as long as the capture took. An unchanged page is not sent again, and the
       picture outlives the hide — that is when it is shown. */
    const got = result<{
      seq: number;
      same: boolean;
      at: number[] | null;
      red: boolean[] | null;
      unchanged: boolean;
      kept: boolean;
    }>("aPaneKeepsAPictureOfItsPage");
    expect(got.seq).toBeGreaterThan(0);
    expect(got.same).toBe(true);
    expect(got.at).toEqual([0, 0, 400, 300]);
    expect(got.red).toEqual([true, true, true]);
    expect(got.unchanged).toBe(true);
    expect(got.kept).toBe(true);
  });

  it("opens a blank tab in front from the +", () => {
    const got = result<{ tab: string; tabs: number; url: string }>("aBlankTabFromThePlus");
    expect(got).toMatchObject({ tab: "t2", tabs: 2 });
  });

  describe("fewer rounds", () => {
    it("says a list that barely changed as its changes, and in full to a new turn", () => {
      const got = result<{ first: string; after: string; nextTurn: string; same: string }>("aListThatBarelyChangedIsItsChanges");
      expect(got.first).toMatch(/^e\d+ textbox "Note"$/m);
      expect(got.after).toMatch(/^changed since the last list/);
      expect(got.after).toMatch(/^~ e\d+ textbox "Note" = "saif@example.com"$/m);
      expect(got.after).not.toContain("Inbox");
      // A list from an earlier turn may have been folded away: the next turn gets it whole.
      expect(got.nextTurn).toContain('button "Inbox"');
      expect(got.same).toMatch(/^unchanged/);
    });

    it("answers a second look at an unchanged page with a sentence, and a changed part with that part", () => {
      type Brief = { png: number; width: number; height: number; same: string; changed: string };
      const got = result<Record<"first" | "again" | "part" | "whole" | "otherTurn", Brief>>("aSecondLookIsASentence");
      expect(got.first.png).toBeGreaterThan(100);
      expect(got.again).toMatchObject({ png: 0, same: expect.stringMatching(/^nothing has changed/) });
      // The box went green: the picture is that part, with a margin — not the page.
      expect(got.part.png).toBeGreaterThan(100);
      expect(got.part.changed).toMatch(/^only part of the page changed/);
      expect(got.part.width).toBeLessThan(got.first.width / 2);
      expect(got.whole.width).toBe(got.first.width);
      expect(got.whole.changed).toBe("");
      expect(got.otherTurn.png).toBeGreaterThan(100);
      expect(got.otherTurn.same).toBe("");
    });

    it("takes several sizes in one look and puts the tab back as it was", () => {
      const got = result<{ sizes: string[]; widths: number[]; viewport: unknown; refused: string }>("severalSizesInOneLook");
      expect(got.sizes).toEqual(["phone 390×844", "1440×900"]);
      expect(got.widths).toEqual([390, 1440]);
      expect(got.viewport).toBeNull();
      expect(got.refused).toContain("watch is not a size I know");
    });

    it("says what an edit did to the app in the tab, once the page has taken it", () => {
      const got = result<{ reacted: string; took: number; list: string }>("anEditTheAppPickedUp");
      expect(got.reacted).toBe("updated");
      // It waited for the request the update made (600ms), not only for it to begin.
      expect(got.took).toBeGreaterThanOrEqual(600);
      // Two lines is shorter said whole than as a change; either way the new button is in it.
      expect(got.list).toMatch(/^(\+ )?e\d+ button "New"$/m);
    });

    it("tells a full reload from a hot update", () => {
      expect(result<{ reacted: string }>("anEditThatReloadedThePage").reacted).toBe("reloaded");
    });

    it("says nothing, quickly, about an edit the page did not react to", () => {
      const got = result<{ reacted: string; took: number }>("anEditThePageIgnored");
      expect(got.reacted).toBe("");
      expect(got.took).toBeLessThan(1_300);
    });

    it("keeps a login's sign-in once it works, sealed, and signs itself in with it when the session ran out", () => {
      const got = result<{
        first: string;
        missed: string;
        kept: string;
        sealed: boolean;
        ownJar: number;
        again: string;
        text: string;
        tabs: { id: string; login: string }[];
        rekept: string;
        keptSteps: string[];
        third: string;
        landed: string;
        landedText: string;
        out: string;
        outUrl: string;
      }>("aLoginKeepsItsSignInAndUsesItAgain");
      expect(got.first).toContain("No sign-in is kept");
      // A wrong password leaves the form there, so nothing is kept from it.
      expect(got.missed).toBe("");
      expect(got.kept).toMatch(/^kept as admin's sign-in for 127\.0\.0\.1:\d+/);
      expect(got.sealed).toBe(true);
      // Its own jar: the browser's own never saw the cookie.
      expect(got.ownJar).toBe(0);
      expect(got.again).toMatch(/signed in with the kept sign-in/);
      expect(got.text).toContain("Dashboard");
      expect(got.tabs).toEqual([{ id: "t1", login: "admin" }]);
      expect(got.landed).toMatch(/signed in again as admin with the kept sign-in/);
      expect(got.landedText).toContain("Dashboard");
      expect(got.out).toMatch(/^signed out — the kept sign-in for admin is not used after a sign-out/);
      expect(got.outUrl).toMatch(/\/signin$/);
      expect(got.rekept).toMatch(/^kept as admin's sign-in/);
      expect(got.keptSteps).toEqual(["fill", "fill", "click"]);
      expect(got.third).toMatch(/signed in with the kept sign-in/);
    });
  });
});

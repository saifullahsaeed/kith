import { beforeAll, describe, expect, it } from "vitest";

import { electron, runInElectron } from "./in-electron.testing";

/**
 * What the browser can reach on a page that draws itself, and the acts a script and a single call
 * share — each asked for the way the server asks, over `/browse`, in a real hidden Electron.
 */

const CASES: Record<string, string> = {
  keysHeldTogether: `
    await browse("open", { url: page("/game") });
    const one = await browse("press", { key: "w+Space", hold: 200 });
    const got = await browse("js", { code: "({ keys, together })" });
    return { did: one.did, ...JSON.parse(got.value) };`,
  aKeyHeldAcrossActs: `
    await browse("open", { url: page("/game") });
    const down = await browse("press", { key: "w", phase: "down" });
    await browse("press", { key: "Space" });
    const during = JSON.parse((await browse("js", { code: "({ keys, together })" })).value);
    const up = await browse("press", { key: "w", phase: "up" });
    await browse("press", { key: "a", phase: "down" });
    await browse("press", { key: "d", phase: "down" });
    const all = await browse("press", { key: "", phase: "up" });
    const after = JSON.parse((await browse("js", { code: "keys" })).value);
    return { down: down.did, during, up: up.did, all: all.did, after };`,
  aSelectorGivenAsTheWords: `
    await browse("open", { url: page("/game") });
    const clicked = await browse("click", { text: "#btn-play" });
    const card = await browse("click", { text: ".shop-shell" });
    const hovered = await browse("hover", { text: "#game" });
    const seen = await browse("wait", { text: "#game", within: 0 });
    const still = await browse("wait", { text: "#game", gone: true, within: 0 });
    const pictured = await browse("look", { text: "#btn-play" });
    const gone = await browse("wait", { text: "#nothing-here", gone: true, within: 0 });
    const missed = await browse("click", { text: "#nothing-here" });
    const steps = views.steps({ owner: "c" }).steps;
    const state = JSON.parse((await browse("js", { code: "({ playing: GAME.playing, shop: GAME.shop })" })).value);
    return {
      clicked: clicked.clicked, card: card.clicked, hovered: hovered.hovered, seen: seen.found, still: still.found,
      pictured: [pictured.width, pictured.height, !!pictured.png], gone: gone.found, missed: missed.options, state,
      selectors: steps.map((step) => step.selector).filter(Boolean),
    };`,
  wordsBeforeSelectors: `
    await browse("open", { url: page("/channels") });
    await browse("click", { text: "#general" });
    return (await browse("tabs")).title;`,
  anUploadIntoASelector: `
    await browse("open", { url: page("/trusted") });
    fs.writeFileSync(userData + "/notes.txt", "hello");
    const got = await browse("upload", { text: "#f", files: [userData + "/notes.txt"] });
    return { error: got.error || "", log: JSON.parse((await browse("js", { code: "events" })).value) };`,
  aDragBetweenPoints: `
    await browse("open", { url: page("/game") });
    await browse("js", { code: "window.moves = []; addEventListener('mousedown', (e) => moves.push(['down', e.clientX, e.clientY])); addEventListener('mouseup', (e) => moves.push(['up', e.clientX, e.clientY])); 1" });
    await browse("drag", { x: 100, y: 120, to: { x: 300, y: 220 } });
    return JSON.parse((await browse("js", { code: "moves" })).value);`,
  aPictureKept: `
    // Kept by the server between calls: here, by the test.
    const kept = {};
    const look = async (url, args = {}) => {
      if (url) await browse("open", { url: page(url) });
      const got = await browse("look", { against: kept, ...args });
      for (const one of got.pictures || []) if (one.baseline === "kept") kept[one.key] = one.png;
      return (got.pictures || []).map(({ png, ...rest }) => ({ ...rest, bytes: png.length })).concat(got.error ? [got.error] : []);
    };
    await browse("open", { url: page("/board?orders=12") });
    await browse("js", { code: "window.ended = 0; addEventListener('animationend', () => ended += 1); 1" });
    const first = await look("");
    const ended = (await browse("js", { code: "ended" })).value;
    const again = await look("/board?orders=12");
    const ticking = await look("", { ignore: ["#clock"] });
    const changed = await look("/board?orders=13", { ignore: ["#clock"] });
    const moving = JSON.parse((await browse("js", { code: "document.getAnimations().map((a) => a.playState)" })).value);
    // In a pane narrower than the page, drawn smaller than it is: the same page, so the same picture.
    views.place({ owner: "c" }, { x: 0, y: 0, width: 700, height: 500 });
    const inAPane = await look("/board?orders=12", { ignore: ["#clock"] });
    const after = views.status({ owner: "c" });
    views.hide({ owner: "c" });
    const sizes = await look("", { sizes: ["phone", "1280x800"], ignore: ["#clock"] });
    const nothing = await look("", { ignore: ["#no-such"] });
    const wrong = await look("", { ignore: ["##"] });
    const all = await look("/board?orders=12&night", { ignore: ["#clock"] });
    const replaced = await look("", { ignore: ["#clock"], update: true });
    const held = await look("", { ignore: ["#clock"] });
    return { ended, first, again, ticking, changed, moving, inAPane, viewport: after && after.viewport, sizes, nothing, wrong, all, replaced, held };`,
  aBrowserForChecks: `
    await browse("open", { url: page("/board?orders=1") });
    await browse("open", { url: page("/board?orders=2") }, "c#check");
    const [mine, checks] = [await browse("tabs"), await browse("tabs", {}, "c#check")];
    const jar = await browse("js", { code: "document.cookie = 'who=me'; document.cookie" });
    const shared = await browse("js", { code: "document.cookie" }, "c#check");
    const refused = await browse("forget");
    await browse("forget", {}, "c#check");
    await browse("forget", {}, "never#check");
    return { mine: mine.url, checks: checks.url, shared: shared.value, refused: refused.error, after: [(await browse("tabs")).url, (await browse("tabs", {}, "c#check")).tabs.length] };`,
  aWatchedValue: `
    await browse("open", { url: page("/game") });
    const first = await browse("js", { name: "player", code: "GAME.player" });
    const wave = await browse("js", { name: "wave", code: "GAME.wave" });
    const still = await browse("click", { text: "Garage" });
    await browse("js", { code: "GAME.player.hp = 85; GAME.wave = 2" }, "c");
    const quiet = await browse("click", { text: "Garage", quiet: true });
    await browse("js", { code: "setTimeout(() => { GAME.player.hp = 60; }, 1200); 1", quiet: true });
    await wait(1300);
    const paused = await browse("watched", {});
    const count = (await browse("tabs")).watching;
    const later = await browse("click", { text: "Garage", turn: "two" });
    const elsewhere = await browse("open", { url: page("/three") });
    const again = await browse("wait", { text: "third", within: 0 });
    const other = await browse("open", { url: page("/three").replace("127.0.0.1", "localhost") });
    await browse("open", { url: page("/game") });
    const back = await browse("wait", { text: "Garage", within: 0 });
    const stopped = await browse("js", { name: "player", action: "clear" });
    const all = await browse("js", { action: "clear" });
    const none = await browse("wait", { text: "third", within: 0 });
    return {
      first: [first.watching, first.watched], wave: wave.watched, still: still.watched, quiet: quiet.watched || "", paused: paused.watched, count,
      later: later.watched, elsewhere: elsewhere.watched, again: again.watched || "", other: other.watched || "", back: back.watched, stopped: stopped.watching, all: all.watching, none: none.watched || "",
    };`,
  aWatchThatCannotBeHeld: `
    await browse("open", { url: page("/scene") });
    const typo = await browse("js", { name: "x", code: "SCENE.(" });
    const big = await browse("js", { name: "scene", code: "SCENE" });
    const notYet = await browse("js", { name: "boss", code: "SCENE.boss.hp" });
    await browse("js", { action: "clear" });
    const never = await browse("js", { name: "never", code: "for(;;){}" });
    await browse("js", { name: "stuck", code: "(() => { while (window.stuck) {} return 1; })()" });
    await browse("js", { code: "window.stuck = true" });
    const started = Date.now();
    const act = await browse("scroll", { by: 10 });
    const took = Date.now() - started;
    await browse("js", { action: "clear" });
    const many = [never.error];
    for (let n = 0; n < 9; n += 1) many.push((await browse("js", { name: "n" + n, code: "ticks" })).error || "");
    return { typo: typo.error, big: big.watched, notYet: notYet.watched, act: [act.url, act.watched], took, many };`,
  whatACanvasPageSaysOfItself: `
    await browse("open", { url: page("/game") });
    const game = (await browse("read")).elements;
    const canvas = game.split("\\n").find((line) => line.includes("canvas")).split(" ")[0];
    await browse("js", { code: "window.at = 0; document.getElementById('game').addEventListener('click', () => { at += 1; }); 1" });
    await browse("click", { ref: canvas });
    const hit = (await browse("js", { code: "at" })).value;
    const scene = (await browse("open", { url: page("/scene") })).elements;
    const form = (await browse("open", { url: page("/form") })).elements;
    return { game, hit, scene, form };`,
  aFilmstrip: `
    await browse("open", { url: page("/game") });
    const still = await browse("look", { frames: 4, over: 500 });
    await browse("click", { text: "INSTALL $115" });
    const started = Date.now();
    const strip = await browse("look", { frames: 4, over: 900 });
    const took = Date.now() - started;
    const one = strip.pictures[0];
    const image = nativeImage.createFromBuffer(Buffer.from(one.png, "base64"));
    const { width, height } = image.getSize();
    const pixels = image.toBitmap();
    /* Where the blue square is in each of the four cells, as a share of the cell. */
    const columns = strip.columns, cell = strip.cell;
    const at = [];
    for (let n = 0; n < 4; n += 1) {
      const left = (n % columns) * (cell.width + 4), top = Math.floor(n / columns) * (cell.height + 24) + 20;
      const y = top + Math.round(cell.height * (240 / 800));
      let x = -1;
      for (let i = 0; i < cell.width; i += 1) { const o = (y * width + left + i) * 4; if (pixels[o] > 200 && pixels[o + 1] < 60 && pixels[o + 2] < 60) { x = i / cell.width; break; } }
      at.push(x);
    }
    const crop = await browse("look", { selector: "#game", frames: 2, over: 200 });
    return { still: still.pictures.map((p) => [p.width, p.height, p.note]), note: one.note, size: [width, height, one.width, one.height], bytes: pixels.length, at, took, crop: [crop.pictures[0].width, crop.pictures[0].height] };`,
};

let results: Record<string, unknown> = {};
const result = <T,>(name: string): T => {
  const got = results[name] as { harnessError?: string } | undefined;
  expect(got?.harnessError, `${name} did not run`).toBeUndefined();
  return got as T;
};

describe.skipIf(!electron)("the browser's reach, in real Electron", () => {
  beforeAll(() => {
    results = runInElectron(CASES);
  }, 270_000);

  describe("an act and its script function reach the same things", () => {
    it("holds ordinary keys down together, and lets them go in turn", () => {
      const got = result<{ did: string; keys: string[]; together: number }>("keysHeldTogether");
      expect(got.keys).toEqual(["+KeyW", "+Space", "-Space", "-KeyW"]);
      expect(got.together).toBeGreaterThan(0);
      expect(got.did).toContain("w+Space (held 0.2s)");
    });

    it("keeps a key down across other acts until it is let go", () => {
      const got = result<{ down: string; during: { keys: string[]; together: number }; up: string; all: string; after: string[] }>("aKeyHeldAcrossActs");
      expect(got.down).toContain("w is down");
      expect(got.during.keys).toEqual(["+KeyW", "+Space", "-Space"]);
      expect(got.during.together).toBeGreaterThan(0);
      expect(got.up).toContain("let go of w");
      expect(got.all).toContain("a, d");
      expect(got.after).toEqual(["+KeyW", "+Space", "-Space", "-KeyW", "+KeyA", "+KeyD", "-KeyA", "-KeyD"]);
    });

    it("takes a selector where the words go, once no words match", () => {
      const got = result<{
        clicked: string;
        card: string;
        hovered: string;
        seen: boolean;
        still: boolean;
        pictured: [number, number, boolean];
        gone: boolean;
        missed: string[];
        state: { playing: boolean; shop: boolean };
        selectors: string[];
      }>("aSelectorGivenAsTheWords");
      expect(got.state).toEqual({ playing: true, shop: true });
      expect(got.clicked).toBe("INSTALL $115");
      expect(got.card).toBe("Garage");
      expect(got.hovered).toBe("#game");
      expect([got.seen, got.still, got.gone]).toEqual([true, false, true]);
      expect(got.pictured[2]).toBe(true);
      expect(got.missed).toContain("INSTALL $115");
      // What is recorded is the selector that found it, so a saved test finds it too.
      expect(got.selectors).toEqual(expect.arrayContaining(["#btn-play", ".shop-shell", "#game"]));
    });

    it("tries the words first: a channel can be called #general", () => {
      expect(result("wordsBeforeSelectors")).toBe("by words");
    });

    it("puts a file into an input named by its selector", () => {
      const got = result<{ error: string; log: string[] }>("anUploadIntoASelector");
      expect(got.error).toBe("");
      expect(got.log).toContain("file:notes.txt");
    });

    it("drags from a point to a point", () => {
      expect(result("aDragBetweenPoints")).toEqual([["down", 100, 120], ["up", 300, 220]]);
    });
  });

  describe("a page that draws itself", () => {
    it("says a watched value on every answer, and what moved in it", () => {
      const got = result<Record<string, string> & { first: [string, string]; count: number }>("aWatchedValue");
      expect(got.first).toEqual(["player", 'player = {"x":40,"hp":100}']);
      expect(got.wave).toBe("player (unchanged)\nwave = 1");
      expect(got.still).toBe("player (unchanged)\nwave = 1 (unchanged)");
      // The js that changed them said so already; a script's own acts say only what moved since.
      expect(got.quiet).toBe("");
      expect(got.paused).toBe("player: hp 85 → 60 (1 other the same)");
      expect(got.count).toBe(2);
      // A new turn is not told "unchanged" against a value it may no longer have.
      expect(got.later).toBe('player = {"x":40,"hp":60}\nwave = 2');
      expect(got.elsewhere).toContain("player: not there now — GAME is not defined");
      expect(got.again).toBe("");
      // Another site is not asked, and coming back to this one is.
      expect(got.other).toBe("");
      expect(got.back).toContain("wave = 1");
      expect(got.stopped).toBe("wave");
      expect(got.all).toBe("nothing");
      expect(got.none).toBe("");
    });

    it("never fails or holds up an act over a value it cannot have", () => {
      const got = result<{ typo: string; big: string; notYet: string; act: [string, string]; took: number; many: string[] }>("aWatchThatCannotBeHeld");
      expect(got.typo).toMatch(/SyntaxError|Unexpected/);
      expect(got.big).toContain('"camera":{"x":0.123,"y":2}');
      expect(got.big.length).toBeLessThan(500);
      expect(got.notYet).toContain("boss: not there now");
      expect(got.act[0]).toContain("/scene");
      expect(got.act[1]).toContain("could not be read in time");
      expect(got.took).toBeLessThan(4_000);
      expect(got.many[0]).toContain("so it is not being watched");
      expect(got.many.slice(1, 9)).toEqual(Array(8).fill(""));
      expect(got.many[9]).toMatch(/8 values/);
    });

    it("lists the canvas as something to point at, and names the state the page keeps", () => {
      const got = result<{ game: string; hit: string; scene: string; form: string }>("whatACanvasPageSaysOfItself");
      expect(got.game).toMatch(/^e\d+ canvas "#game" 900×600, drawn by the page$/m);
      expect(got.hit).toBe("1");
      expect(got.game).toMatch(/^page state: .*GAME \{playing, wave, player, shop, start\(\)\}/m);
      expect(got.game).not.toContain("alert()");
      expect(got.scene).toMatch(/^page state: .*SCENE \{camera, meshes, render\(\), self, el\}/m);
      expect(got.scene).toContain("step()");
      expect(got.scene).not.toContain("__vite");
      expect(got.scene.match(/ canvas /g)).toHaveLength(1);
      expect(got.form).not.toContain("page state");
    });

    it("keeps a picture of the page and holds the next one to it", () => {
      type Shot = { width: number; height: number; baseline: string; bytes: number; same?: string; note?: string };
      const got = result<Record<string, Shot[]> & { ended: string; moving: string[]; wrong: string[] }>("aPictureKept");
      expect(got.first).toHaveLength(1);
      expect(got.first?.[0]).toMatchObject({ width: 1280, height: 800, baseline: "kept" });
      expect(got.first?.[0]?.bytes).toBeGreaterThan(1_000);
      // Its clock ticks on every load; nothing else about it changed, its spinner included.
      expect(got.again?.[0]).toMatchObject({ baseline: "different" });
      expect(got.ticking?.[0]).toMatchObject({ baseline: "same", bytes: 0 });
      expect(got.changed?.[0]).toMatchObject({ baseline: "different" });
      expect(got.changed?.[0]?.note).toMatch(/^\d+(\.\d+)?% of it differs, all of it in the \d+×\d+ at \d+,\d+/);
      expect(got.changed?.[0]?.bytes).toBeGreaterThan(200);
      // Held still for the picture and no more: both go on from where they were, and the page is
      // not told that one of them ended.
      expect(got.moving).toEqual(["running", "running"]);
      expect(got.ended).toBe("0");
      expect(got.inAPane?.[0]).toMatchObject({ width: 1280, height: 800, baseline: "same" });
      expect(got.sizes?.map((one) => one.baseline)).toEqual(["kept", "same"]);
      expect(got.nothing?.[0]?.note).toContain("nothing on the page is #no-such");
      expect(got.wrong[0]).toContain("## is not a CSS selector");
      expect(got.all?.[0]).toMatchObject({ baseline: "different" });
      expect(got.replaced?.[0]).toMatchObject({ baseline: "kept" });
      expect(got.held?.[0]).toMatchObject({ baseline: "same" });
    });

    it("runs checks in a browser of their own, with the same logins, that is shut when it is done with", () => {
      const got = result<{ mine: string; checks: string; shared: string; refused: string; after: [string, number] }>("aBrowserForChecks");
      expect(got.mine).toContain("orders=1");
      expect(got.checks).toContain("orders=2");
      expect(got.shared).toContain("who=me");
      expect(got.refused).toContain("only a check's browser");
      expect(got.after[0]).toContain("orders=1");
      expect(got.after[1]).toBe(0);
    });

    it("puts several moments in one picture, each with its time, and says when nothing moved", () => {
      const got = result<{
        still: [number, number, string][];
        note: string;
        size: [number, number, number, number];
        bytes: number;
        at: number[];
        took: number;
        crop: [number, number];
      }>("aFilmstrip");
      expect(got.still).toHaveLength(1);
      expect(got.still[0]?.[2]).toMatch(/^nothing moved in 0\.\d\ds/);
      expect(got.note).toMatch(/^4 moments over [01]\.\d\ds, left to right.* Moving: the \d+×\d+ at \d+,\d+/);
      const [width, height, saidWidth, saidHeight] = got.size;
      expect([width, height]).toEqual([saidWidth, saidHeight]);
      expect(got.bytes).toBe(width * height * 4);
      expect(width).toBeLessThanOrEqual(1_290);
      // The square is further along in each.
      expect(got.at.every((x) => x >= 0)).toBe(true);
      expect([...got.at].sort((a, b) => a - b)).toEqual(got.at);
      expect(new Set(got.at).size).toBe(4);
      expect(got.took).toBeLessThan(4_000);
      expect(got.crop[0]).toBeGreaterThan(got.crop[1]);
    });
  });
});

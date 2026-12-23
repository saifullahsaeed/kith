/**
 * The `.dc.html` runtime, booted the way a frame boots it: a document with an `<x-dc>` template
 * and a `text/x-dc` logic script, then `start(window)`, then assertions on the DOM.
 *
 * Vitest's jsdom runs inserted `<script>` elements (its default is `runScripts: "dangerously"`),
 * but in the *jsdom* window, not in this file's global: `window` here is Node's global object. So
 * the runtime is always handed `jsdom.window`, which is where the compiled logic's
 * `window.__dc.define(...)` call looks for it.
 */
import { afterEach, describe, expect, it, vi } from "vitest";
import { render } from "preact";
import { install, start, type DCApi } from "./runtime";
import { toVNodes } from "./render";
import { parseTemplate } from "./template";
import { parseDataProps, readDataProps } from "./props";

type FrameWindow = Window & typeof globalThis & { __dc?: DCApi };
/** jsdom has no `fetch`: a test that imports gives the frame one. */
const frameFetch = () => win as unknown as { fetch?: unknown };
const win = (globalThis as unknown as { jsdom: { window: FrameWindow } }).jsdom.window;
const doc = win.document;

/** A frame's document: `body` is what sits in `<body>`, at `path` on the ticket's origin. */
function load(body: string, path = "/canvas/Home.dc.html") {
  delete win.__dc;
  win.history.replaceState(null, "", path);
  doc.head.innerHTML = "";
  doc.body.innerHTML = body;
}

function boot(): DCApi {
  start(win);
  return win.__dc!;
}

/** Logic, as a component file carries it. */
function logic(code: string, props?: string): string {
  const attr = props === undefined ? "" : ` data-props='${props}'`;
  return `<script type="text/x-dc" data-dc-script${attr}>\n${code}\n</script>`;
}

/** Let Preact's batched re-render (a microtask) and any loads settle. */
async function settle() {
  await new Promise((resolve) => setTimeout(resolve, 0));
}

/** A `fetch` that answers from a table of sibling files, and 404 for anything else. */
function serve(files: Record<string, string>) {
  const fetch = vi.fn(async (url: string) => {
    const name = new URL(url).pathname.split("/").pop()!;
    const text = files[name];
    return {
      ok: text !== undefined,
      status: text === undefined ? 404 : 200,
      text: async () => text ?? "",
    };
  });
  frameFetch().fetch = fetch;
  return fetch;
}

const text = (selector: string) => doc.querySelector(selector)?.textContent;

afterEach(() => {
  const root = doc.querySelector("[data-dc-root]");
  if (root) render(null, root);
  delete frameFetch().fetch;
});

describe("the .dc.html runtime", () => {
  it("test_holes_fill_from_renderVals", async () => {
    load(`
      <x-dc>
        <h1 id="t">{{title}}</h1>
        <p id="p">{{ user.name }} has {{count}} items</p>
        <p id="lit">{{'quoted'}} {{42}} {{"double"}}</p>
      </x-dc>
      ${logic(`class Component extends DCLogic {
        renderVals() { return { title: "Inbox", user: { name: "Sara" }, count: 3 }; }
      }`)}`);
    const dc = boot();
    await dc.ready;

    expect(text("#t")).toBe("Inbox");
    expect(text("#p")).toBe("Sara has 3 items");
    expect(text("#lit")).toBe("quoted 42 double");
    expect(doc.querySelector("x-dc")).toBeNull();
    expect(doc.querySelector("[data-dc-root] #t")).not.toBeNull();
    expect(dc.errors).toEqual([]);
  });

  it("test_an_expression_in_a_hole_is_an_error_not_a_crash", async () => {
    load(`
      <x-dc><p id="p">x{{ a + b }}y</p><p id="after">{{a}}</p></x-dc>
      ${logic(`class Component extends DCLogic { renderVals() { return { a: 1, b: 2 }; } }`)}`);
    const dc = boot();
    await dc.ready;

    expect(text("#p")).toBe("xy");
    expect(text("#after")).toBe("1");
    expect(dc.errors[0].kind).toBe("hole");
    expect(dc.errors[0].message).toContain("a + b");
  });

  it("reports an unknown name once, however often it renders, and a missing key on a real object not at all", async () => {
    load(`
      <x-dc>
        <p id="p">{{titel}}</p>
        <sc-for list="{{rows}}" as="r"><i>{{r.open}}</i></sc-for>
        <button id="b" onClick="{{bump}}">{{n}}</button>
      </x-dc>
      ${logic(`class Component extends DCLogic {
        state = { n: 0 };
        renderVals() { return { rows: [{}, {}], n: this.state.n, bump: () => this.setState({ n: this.state.n + 1 }) }; }
      }`)}`);
    const dc = boot();
    await dc.ready;
    (doc.querySelector("#b") as HTMLButtonElement).click();
    await settle();

    expect(text("#b")).toBe("1");
    expect(dc.errors).toHaveLength(1);
    expect(dc.errors[0]).toMatchObject({ kind: "hole" });
    expect(dc.errors[0].message).toContain("titel");
  });

  it("test_attribute_binding_kinds", async () => {
    load(`
      <x-dc>
        <div id="d" title="plain" data-x="{{obj}}" aria-label="n={{n}}!" class="card {{size}}"></div>
        <label id="l" for="{{field}}">Name</label>
        <input id="c" type="checkbox" checked="{{off}}">
        <button id="dis" disabled>no</button>
      </x-dc>
      ${logic(`class Component extends DCLogic {
        renderVals() { return { obj: { deep: true }, n: 3, size: "big", field: "name", off: false }; }
      }`)}`);
    const dc = boot();
    await dc.ready;

    const div = doc.querySelector("#d")!;
    expect(div.getAttribute("title")).toBe("plain");
    expect(div.getAttribute("aria-label")).toBe("n=3!");
    expect(div.className).toBe("card big");
    expect((doc.querySelector("#l") as HTMLLabelElement).htmlFor).toBe("name");
    // A whole-value hole is the raw value: `false`, not the string "false" (which would check it).
    expect((doc.querySelector("#c") as HTMLInputElement).checked).toBe(false);
    // A literal boolean attribute keeps its HTML meaning.
    expect((doc.querySelector("#dis") as HTMLButtonElement).disabled).toBe(true);

    // The raw value, read back through the vnode: the object itself, and `className`, not `class`.
    const nodes = parseTemplate(
      new win.DOMParser().parseFromString(`<x-dc><div data-x="{{obj}}" class="a {{b}}"></div></x-dc>`, "text/html")
        .querySelector("x-dc")!,
    );
    const obj = { deep: true };
    const report = vi.fn();
    const [vnode] = toVNodes(nodes, { obj, b: "z" }, { report, chain: [], base: win.location.href, rt: null! }) as {
      props: Record<string, unknown>;
    }[];
    expect(vnode.props["data-x"]).toBe(obj);
    expect(vnode.props.className).toBe("a z");
    expect("class" in vnode.props).toBe(false);
    expect(report).not.toHaveBeenCalled();
    expect(dc.errors).toEqual([]);
  });

  it("test_onClick_setState_rerenders", async () => {
    load(`
      <x-dc>
        <button id="b" onClick="{{toggle}}">{{label}}</button>
        <button id="r" onClick="{{reset}}">reset</button>
      </x-dc>
      ${logic(`class Component extends DCLogic {
        state = { n: 0 };
        reset() { this.setState({ n: 0 }); }
        renderVals() {
          return { label: "Clicked " + this.state.n, toggle: () => this.setState((s) => ({ n: s.n + 1 })) };
        }
      }`)}`);
    const dc = boot();
    await dc.ready;
    const button = doc.querySelector("#b") as HTMLButtonElement;

    button.click();
    button.click();
    await settle();
    expect(text("#b")).toBe("Clicked 2");

    // A method on the component is found by name too, and bound to it.
    (doc.querySelector("#r") as HTMLButtonElement).click();
    await settle();
    expect(text("#b")).toBe("Clicked 0");
    expect(dc.errors).toEqual([]);
  });

  it("runs componentDidMount and componentDidUpdate with what came before", async () => {
    load(`
      <x-dc><p id="p">{{seen}}</p><button id="b" onClick="{{go}}">go</button></x-dc>
      ${logic(`class Component extends DCLogic {
        state = { n: 0, seen: "" };
        componentDidMount() { this.setState({ seen: "mounted" }); }
        componentDidUpdate(prevProps, prevState) {
          if (prevState.n !== this.state.n) this.setState({ seen: "from " + prevState.n + " to " + this.state.n });
        }
        renderVals() { return { seen: this.state.seen, go: () => this.setState({ n: this.state.n + 1 }) }; }
      }`)}`);
    const dc = boot();
    await dc.ready;
    expect(text("#p")).toBe("mounted");

    (doc.querySelector("#b") as HTMLButtonElement).click();
    await settle();
    expect(text("#p")).toBe("from 0 to 1");
  });

  it("test_sc_for_repeats_with_index", async () => {
    load(`
      <x-dc>
        <ul id="u"><sc-for list="{{items}}" as="it" hint-placeholder-count="2"><li>{{$index}}:{{it.name}}</li></sc-for></ul>
        <sc-for list="{{nothing}}" as="x"><b>never</b></sc-for>
      </x-dc>
      ${logic(`class Component extends DCLogic {
        renderVals() { return { items: [{ name: "a" }, { name: "b" }, { name: "c" }], nothing: null }; }
      }`)}`);
    const dc = boot();
    await dc.ready;

    expect([...doc.querySelectorAll("#u li")].map((li) => li.textContent)).toEqual(["0:a", "1:b", "2:c"]);
    expect(doc.querySelector("b")).toBeNull();
    expect(doc.querySelector("sc-for")).toBeNull();
    expect(dc.errors).toEqual([]);
  });

  it("test_sc_if_branches", async () => {
    load(`
      <x-dc>
        <sc-if value="{{open}}" hint-placeholder-val="{{true}}"><p id="yes">open</p></sc-if>
        <sc-if value="{{closed}}" hint-placeholder-val="{{false}}"><p id="no">closed</p></sc-if>
        <button id="b" onClick="{{flip}}">flip</button>
      </x-dc>
      ${logic(`class Component extends DCLogic {
        state = { open: true };
        renderVals() { return { open: this.state.open, closed: !this.state.open, flip: () => this.setState({ open: !this.state.open }) }; }
      }`)}`);
    const dc = boot();
    await dc.ready;
    expect(doc.querySelector("#yes")).not.toBeNull();
    expect(doc.querySelector("#no")).toBeNull();

    (doc.querySelector("#b") as HTMLButtonElement).click();
    await settle();
    expect(doc.querySelector("#yes")).toBeNull();
    expect(doc.querySelector("#no")).not.toBeNull();
    expect(doc.querySelector("sc-if")).toBeNull();
  });

  it("test_dc_import_mounts_a_sibling_with_props", async () => {
    const fetch = serve({
      "Card.dc.html": `<!doctype html><html><head><script src="./support.js"></script></head><body>
        <x-dc>
          <helmet><style id="card-style">.card { padding: 4px }</style></helmet>
          <div class="card" style="color: {{accentColor}}"><h2>{{title}}</h2><span>{{shout}}</span></div>
        </x-dc>
        ${logic(`class Component extends DCLogic {
          renderVals() { return { shout: String(this.props.title).toUpperCase() + "!" }; }
        }`)}
      </body></html>`,
    });
    load(`
      <x-dc>
        <section id="s"><dc-import name="Card" hint-size="300x200" title="Hello" accent-color="{{accent}}"></dc-import></section>
      </x-dc>
      ${logic(`class Component extends DCLogic { renderVals() { return { accent: "red" }; } }`)}`);
    const dc = boot();
    await dc.ready;

    expect(fetch).toHaveBeenCalledTimes(1);
    expect(fetch.mock.calls[0][0]).toBe("http://localhost:3000/canvas/Card.dc.html");
    const card = doc.querySelector("#s .card") as HTMLElement;
    expect(card).not.toBeNull();
    expect(card.querySelector("h2")!.textContent).toBe("Hello");
    expect(card.querySelector("span")!.textContent).toBe("HELLO!");
    expect(card.style.color).toBe("red");
    // The child's helmet lands in the head, once.
    expect(doc.head.querySelectorAll("#card-style")).toHaveLength(1);
    expect(doc.querySelector("dc-import")).toBeNull();
    expect(dc.errors).toEqual([]);
  });

  it("keeps an imported component's state when something before it comes and goes", async () => {
    serve({
      "Counter.dc.html": `<x-dc><button id="count" onClick="{{bump}}">{{n}}</button></x-dc>
        ${logic(`class Component extends DCLogic {
          state = { n: 0 };
          renderVals() { return { n: this.state.n, bump: () => this.setState({ n: this.state.n + 1 }) }; }
        }`)}`,
    });
    load(`
      <x-dc>
        <sc-if value="{{extra}}"><p id="extra">extra</p><p>more</p></sc-if>
        <dc-import name="Counter"></dc-import>
        <button id="toggle" onClick="{{flip}}">flip</button>
      </x-dc>
      ${logic(`class Component extends DCLogic {
        state = { extra: false };
        renderVals() { return { extra: this.state.extra, flip: () => this.setState({ extra: !this.state.extra }) }; }
      }`)}`);
    const dc = boot();
    await dc.ready;
    (doc.querySelector("#count") as HTMLButtonElement).click();
    await settle();
    expect(text("#count")).toBe("1");

    (doc.querySelector("#toggle") as HTMLButtonElement).click();
    await settle();
    expect(doc.querySelector("#extra")).not.toBeNull();
    expect(text("#count")).toBe("1");
    expect(dc.errors).toEqual([]);
  });

  it("draws two imports of one file side by side as two, fetched once", async () => {
    const fetch = serve({ "Tag.dc.html": `<x-dc><b class="tag">{{label}}</b></x-dc>` });
    load(`<x-dc><p id="p"><dc-import name="Tag" label="one"></dc-import><dc-import name="Tag" label="two"></dc-import></p></x-dc>`);
    const dc = boot();
    await dc.ready;

    expect([...doc.querySelectorAll("#p .tag")].map((b) => b.textContent)).toEqual(["one", "two"]);
    expect(fetch).toHaveBeenCalledTimes(1);
    expect(dc.errors).toEqual([]);
  });

  it("test_dc_import_cycle_stops", async () => {
    // A (this document) imports B; B imports A.
    const fetch = serve({
      "A.dc.html": `<x-dc><p>a</p><dc-import name="B"></dc-import></x-dc>`,
      "B.dc.html": `<x-dc><p id="b">b</p><dc-import name="A"></dc-import></x-dc>`,
    });
    load(`<x-dc><p id="a">a</p><dc-import name="B"></dc-import></x-dc>`, "/canvas/A.dc.html");
    const dc = boot();
    await dc.ready;

    expect(text("#a")).toBe("a");
    expect(text("#b")).toBe("b");
    expect(doc.querySelectorAll("#a")).toHaveLength(1);
    expect(dc.errors).toHaveLength(1);
    expect(dc.errors[0].kind).toBe("import");
    expect(fetch).toHaveBeenCalledTimes(1);
  });

  it("stops a chain of imports at depth 8", async () => {
    const files: Record<string, string> = {};
    for (let i = 1; i < 20; i++) files[`N${i}.dc.html`] = `<x-dc><i class="n">${i}</i><dc-import name="N${i + 1}"></dc-import></x-dc>`;
    serve(files);
    load(`<x-dc><dc-import name="N1"></dc-import></x-dc>`);
    const dc = boot();
    await dc.ready;

    expect(doc.querySelectorAll("i.n")).toHaveLength(8);
    expect(dc.errors).toHaveLength(1);
    expect(dc.errors[0].kind).toBe("import");
    expect(dc.errors[0].message).toContain("8");
  });

  it("reports an import that is not there, and keeps the rest", async () => {
    serve({});
    load(`<x-dc><p id="p">still here</p><dc-import name="Gone"></dc-import></x-dc>`);
    const dc = boot();
    await dc.ready;

    expect(text("#p")).toBe("still here");
    expect(dc.errors).toEqual([{ kind: "import", message: expect.stringContaining("404") }]);
  });

  it("test_data_props_entities_decode", async () => {
    const source = `<x-dc><p>{{label}}</p></x-dc>
      ${logic(
        `class Component extends DCLogic { renderVals() { return { label: "x" }; } }`,
        `{"title":{"editor":"text","default":"Tom &amp; Jerry&#39;s"},"$preview":{"width":800,"height":600}}`,
      )}`;

    // From the file's text, as the Tweaks panel reads it: entities decoded exactly once.
    const fromSource = readDataProps(source, new win.DOMParser());
    expect(fromSource.props.title.default).toBe("Tom & Jerry's");
    expect(fromSource.preview).toEqual({ w: 800, h: 600 });
    // An attribute value the DOM already decoded is not decoded again.
    expect(parseDataProps(`{"a":{"default":"&amp;"}}`).props.a.default).toBe("&amp;");
    expect(parseDataProps(`{"$preview":"mobile"}`).preview).toEqual({ w: 390, h: 844 });
    expect(parseDataProps(`{"$preview":"600x800"}`).preview).toEqual({ w: 600, h: 800 });

    // Booted, the same attribute parses without a "props" error.
    load(source);
    const dc = boot();
    await dc.ready;
    expect(dc.errors).toEqual([]);
  });

  it("reports data-props that are not JSON", async () => {
    load(`<x-dc><p id="p">ok</p></x-dc>${logic(`class Component extends DCLogic {}`, `{"title": nope}`)}`);
    const dc = boot();
    await dc.ready;

    expect(text("#p")).toBe("ok");
    expect(dc.errors).toEqual([{ kind: "props", message: expect.stringContaining("data-props") }]);
  });

  it("test_setProps_rerenders_with_tweaked_value", async () => {
    load(`
      <x-dc><p id="p" style="color: {{color}}">{{label}}</p></x-dc>
      ${logic(
        `class Component extends DCLogic {
          renderVals() { return { label: this.props.label ?? "Default", color: this.props.color ?? "black" }; }
        }`,
        `{"label":{"editor":"text","default":"From data-props"}}`,
      )}`);
    // A call that arrives before the runtime has drawn is kept, not lost.
    install(win).setProps({ color: "blue" });
    const dc = boot();
    await dc.ready;
    // Defaults seed only the Tweaks editor: they are not this.props.
    expect(text("#p")).toBe("Default");
    expect((doc.querySelector("#p") as HTMLElement).style.color).toBe("blue");

    dc.setProps({ label: "Tweaked" });
    await settle();
    expect(text("#p")).toBe("Tweaked");
    // Merged, not replaced.
    expect((doc.querySelector("#p") as HTMLElement).style.color).toBe("blue");
  });

  it("knows a declared prop by name before it has a value, here and in an import", async () => {
    serve({
      "Badge.dc.html": `<x-dc><b id="badge" style="color: {{tone}}">{{text}}</b></x-dc>
        ${logic(`class Component extends DCLogic {}`, `{"tone":{"editor":"color","default":"red"}}`)}`,
    });
    load(`
      <x-dc><p id="p" style="color: {{color}}">hi</p><dc-import name="Badge" text="new"></dc-import></x-dc>
      ${logic(`class Component extends DCLogic {}`, `{"color":{"editor":"color","default":"green"},"$preview":"mobile"}`)}`);
    const dc = boot();
    await dc.ready;
    // Declared but not yet given: empty, and not "unknown" (defaults are the Tweaks editor's only).
    expect((doc.querySelector("#p") as HTMLElement).style.color).toBe("");
    expect(text("#badge")).toBe("new");
    expect(dc.errors).toEqual([]);

    dc.setProps({ color: "blue" });
    await settle();
    expect((doc.querySelector("#p") as HTMLElement).style.color).toBe("blue");
  });

  it("opens in the state its address asks for: declared props only, as the kind each one is", async () => {
    const declared = `{"status": {"editor": "enum", "options": ["open", "rejected"], "default": "open"},
      "step": {"editor": "int", "default": 1}, "late": false, "level": {"editor": "enum", "options": [1, 2]}, "note": ""}`;
    const page = `<x-dc><p id="p">{{said}}</p></x-dc>
      ${logic("class Component extends DCLogic { renderVals() { return { said: JSON.stringify(this.props) }; } }", declared)}`;
    const said = () => JSON.parse(text("#p")!);

    load(page, "/canvas/Detail.dc.html?v=12%3A9&status=rejected&step=3&late&level=2&note=a+b%26c&other=x#top");
    const dc = boot();
    await settle();
    expect(said()).toEqual({ status: "rejected", step: 3, late: true, level: 2, note: "a b&c" });

    // The canvas's saved tweaks come after, and the link's state still wins: it is why it was opened.
    dc.setProps({ status: "open", colour: "red" });
    await settle();
    expect(said()).toMatchObject({ status: "rejected", colour: "red" });

    // What a prop cannot be is left out rather than handed over as text.
    load(page, "/canvas/Detail.dc.html?status=nonsense&step=soon&late=false&level=9");
    boot();
    await settle();
    expect(said()).toEqual({ late: false });
  });

  it("leaves what he types in a field written with a literal value, across a redraw", async () => {
    load(`
      <x-dc>
        <input id="email" value="jane@example.com"><input id="agree" type="checkbox" checked>
        <button id="b" onClick="{{bump}}">{{n}}</button>
      </x-dc>
      ${logic(`class Component extends DCLogic {
        state = { n: 0 };
        renderVals() { return { n: this.state.n, bump: () => this.setState({ n: this.state.n + 1 }) }; }
      }`)}`);
    const dc = boot();
    await dc.ready;
    const email = doc.querySelector("#email") as HTMLInputElement;
    const agree = doc.querySelector("#agree") as HTMLInputElement;
    expect(email.value).toBe("jane@example.com");
    expect(agree.checked).toBe(true);

    email.value = "sara@example.com";
    agree.checked = false;
    (doc.querySelector("#b") as HTMLButtonElement).click();
    await settle();
    expect(text("#b")).toBe("1");
    expect(email.value).toBe("sara@example.com");
    expect(agree.checked).toBe(false);
    expect(dc.errors).toEqual([]);
  });

  it("onChange on a text field fires as he types, as in React, and a checkbox's still on change", async () => {
    load(`
      <x-dc>
        <input id="q" value="{{q}}" onChange="{{setQ}}">
        <textarea id="t" onChange="{{setNote}}"></textarea>
        <input id="c" type="checkbox" onChange="{{tick}}">
        <p id="echo">{{q}}|{{note}}|{{ticks}}</p>
        <button id="other" onClick="{{other}}">{{n}}</button>
      </x-dc>
      ${logic(`class Component extends DCLogic {
        state = { q: "", note: "", ticks: 0, n: 0 };
        renderVals() {
          return {
            ...this.state,
            setQ: (e) => this.setState({ q: e.target.value }),
            setNote: (e) => this.setState({ note: e.target.value }),
            tick: () => this.setState({ ticks: this.state.ticks + 1 }),
            other: () => this.setState({ n: this.state.n + 1 }),
          };
        }
      }`)}`);
    const dc = boot();
    await dc.ready;
    const q = doc.querySelector("#q") as HTMLInputElement;
    const note = doc.querySelector("#t") as HTMLTextAreaElement;

    q.value = "hel";
    q.dispatchEvent(new win.Event("input", { bubbles: true }));
    note.value = "hi";
    note.dispatchEvent(new win.Event("input", { bubbles: true }));
    (doc.querySelector("#c") as HTMLInputElement).click();
    await settle();
    expect(text("#echo")).toBe("hel|hi|1");

    // An unrelated redraw keeps what he typed: the state has it.
    (doc.querySelector("#other") as HTMLButtonElement).click();
    await settle();
    expect(text("#other")).toBe("1");
    expect(q.value).toBe("hel");
    expect(dc.errors).toEqual([]);
  });

  it("onDoubleClick fires on a double click", async () => {
    load(`
      <x-dc><div id="d" onDoubleClick="{{open}}">{{count}}</div></x-dc>
      ${logic(`class Component extends DCLogic {
        state = { count: 0 };
        renderVals() { return { count: this.state.count, open: () => this.setState({ count: this.state.count + 1 }) }; }
      }`)}`);
    const dc = boot();
    await dc.ready;

    doc.querySelector("#d")!.dispatchEvent(new win.MouseEvent("dblclick", { bubbles: true }));
    await settle();
    expect(text("#d")).toBe("1");
  });

  it("a literal value on a select or a textarea is where it starts, not where it is held", async () => {
    load(`
      <x-dc>
        <select id="s" value="b"><option>a</option><option value="b">B</option><option value="c">C</option></select>
        <textarea id="t" value="start"></textarea>
        <button id="b" onClick="{{bump}}">{{n}}</button>
      </x-dc>
      ${logic(`class Component extends DCLogic {
        state = { n: 0 };
        renderVals() { return { n: this.state.n, bump: () => this.setState({ n: this.state.n + 1 }) }; }
      }`)}`);
    const dc = boot();
    await dc.ready;
    const select = doc.querySelector("#s") as HTMLSelectElement;
    const area = doc.querySelector("#t") as HTMLTextAreaElement;
    expect(select.value).toBe("b");
    expect(area.value).toBe("start");

    select.value = "c";
    select.dispatchEvent(new win.Event("change", { bubbles: true }));
    area.value = "typed";
    (doc.querySelector("#b") as HTMLButtonElement).click();
    await settle();
    expect(text("#b")).toBe("1");
    expect(select.value).toBe("c");
    expect(area.value).toBe("typed");
    expect(dc.errors).toEqual([]);
  });

  it("gives up on an import that never answers, after 8 seconds, so ready still resolves", async () => {
    vi.useFakeTimers();
    try {
      const fetch = vi.fn((_url: string, _init?: { signal?: AbortSignal }) => new Promise(() => {}));
      frameFetch().fetch = fetch;
      load(`<x-dc><p id="p">here</p><dc-import name="Slow"></dc-import></x-dc>`);
      const dc = boot();
      let ready = false;
      void dc.ready.then(() => (ready = true));

      await vi.advanceTimersByTimeAsync(7000);
      expect(ready).toBe(false);
      for (let i = 0; i < 5 && !ready; i++) await vi.advanceTimersByTimeAsync(2000);

      expect(ready).toBe(true);
      expect(text("#p")).toBe("here");
      expect(dc.errors).toEqual([{ kind: "import", message: expect.stringContaining("8s") }]);
      expect(fetch.mock.calls[0][1]?.signal?.aborted).toBe(true);
    } finally {
      vi.useRealTimers();
    }
  });

  it("test_helmet_moves_to_head", async () => {
    load(`
      <x-dc>
        <helmet><style id="s">.a { color: red }</style><title>Home</title></helmet>
        <p class="a" id="p">x</p>
      </x-dc>`);
    const dc = boot();
    await dc.ready;

    expect(doc.querySelector("#s")!.parentElement).toBe(doc.head);
    expect(doc.head.querySelector("title")!.textContent).toBe("Home");
    expect(doc.querySelector("helmet")).toBeNull();
    expect(text("#p")).toBe("x");
    expect(dc.errors).toEqual([]);
  });

  it("test_a_plain_html_document_is_left_alone", async () => {
    const body = `<main><h1>Plain</h1><p>{{not a hole here}}</p></main>`;
    load(body);
    const dc = boot();
    await dc.ready;

    expect(doc.body.innerHTML).toBe(body);
    expect(doc.querySelector("[data-dc-root]")).toBeNull();
    expect(dc.errors).toEqual([]);
  });

  it("reports a script that does not compile, and still draws the template", async () => {
    // Vitest's jsdom escalates every window "error" event unless the test itself listens through
    // the global `addEventListener` (the runtime's own listener is on the jsdom window, which
    // vitest doesn't count). A browser has no such escalation; this test expects the event.
    const expected = (event: Event) => event.preventDefault();
    addEventListener("error", expected);
    load(`<x-dc><p id="p">{{$index}}static</p></x-dc>${logic(`class Component extends DCLogic { renderVals() { return {; } }`)}`);
    let dc: DCApi;
    try {
      dc = boot();
    } finally {
      removeEventListener("error", expected);
    }
    await dc.ready;

    expect(text("#p")).toBe("static");
    expect(dc.errors.map((e) => e.kind)).toEqual(["script", "hole"]);
  });

  it("drops script elements inside the template, so the runtime never boots twice", async () => {
    load(`<x-dc><p id="p">one</p><script src="./support.js"></script></x-dc>`);
    const dc = boot();
    await dc.ready;

    expect(text("#p")).toBe("one");
    expect(doc.querySelectorAll("[data-dc-root] script")).toHaveLength(0);
    // Booting again is a no-op.
    start(win);
    expect(doc.querySelectorAll("[data-dc-root]")).toHaveLength(1);
  });
});

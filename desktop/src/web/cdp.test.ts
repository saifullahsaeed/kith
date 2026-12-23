import { describe, expect, it } from "vitest";

import { keyDef, maskSecrets, parseKey } from "./cdp";

describe("keys a model can press", () => {
  it("reads chords into a key and the protocol's modifier bits", () => {
    expect(parseKey("Control+Shift+K")).toMatchObject({ def: { key: "K", code: "KeyK", keyCode: 75 }, modifiers: 2 | 8 });
    expect(parseKey("Meta+a")).toMatchObject({ def: { code: "KeyA" }, modifiers: 4 });
    expect(parseKey("Shift+Tab")).toMatchObject({ def: { key: "Tab" }, modifiers: 8 });
  });

  it("knows named keys by any usual spelling, and a modifier on its own", () => {
    expect(parseKey("Esc")).toMatchObject({ def: { key: "Escape" } });
    expect(parseKey("up")).toMatchObject({ def: { key: "ArrowUp" } });
    expect(parseKey("Space")).toMatchObject({ def: { key: " ", text: " " } });
    expect(parseKey("F5")).toMatchObject({ def: { key: "F5", keyCode: 116 } });
    expect(parseKey("Shift")).toMatchObject({ def: { key: "Shift", code: "ShiftLeft" }, modifiers: 0 });
  });

  it("holds ordinary keys together: the last one last, the others with it", () => {
    // `press("w+Space")` — run and jump — was refused as "w is not a modifier" (Dec 22, a game).
    expect(parseKey("w+Space")).toMatchObject({ def: { key: " " }, others: [{ key: "w", code: "KeyW" }], modifiers: 0 });
    expect(parseKey("Shift+w+Space")).toMatchObject({ def: { key: " " }, others: [{ code: "KeyW" }], modifiers: 8 });
    expect(parseKey("ArrowUp+ArrowLeft")).toMatchObject({ def: { key: "ArrowLeft" }, others: [{ key: "ArrowUp" }] });
    expect(parseKey("Control+A")).toMatchObject({ others: [] });
  });

  it("types the character a printable key makes", () => {
    expect(keyDef("a")).toMatchObject({ text: "a", code: "KeyA" });
    expect(keyDef("a", true)).toMatchObject({ text: "A" });
    expect(keyDef("7")).toMatchObject({ text: "7", code: "Digit7" });
    expect(keyDef("/")).toMatchObject({ code: "Slash", keyCode: 191 });
  });

  it("says why when it is not a key", () => {
    expect(parseKey("Hyper+K")).toEqual({ problem: "Hyper is not a modifier — use Control, Alt, Shift or Meta" });
    expect(parseKey("Banana")).toEqual({ problem: "Banana is not a key this can press" });
  });
});

describe("request bodies, as `network` shows them", () => {
  it("hides a sign-in form's password and keeps the rest", () => {
    expect(maskSecrets("email=a%40b.com&password=hunter2&remember=1")).toBe("email=a%40b.com&password=[hidden]&remember=1");
  });

  it("hides secret-named fields at any depth of a JSON body", () => {
    expect(JSON.parse(maskSecrets('{"user":{"email":"a@b.com","pwd":"x"},"otp":"123456","items":[{"cardNumber":"4242"}]}'))).toEqual({
      user: { email: "a@b.com", pwd: "[hidden]" },
      otp: "[hidden]",
      items: [{ cardNumber: "[hidden]" }],
    });
  });

  it("withholds a body it cannot read that names a secret, and leaves an ordinary one alone", () => {
    expect(maskSecrets("--boundary\r\nname=\"password\"\r\n\r\nx")).toContain("withheld");
    expect(maskSecrets('{"title":"hello"}')).toBe('{"title":"hello"}');
  });
});

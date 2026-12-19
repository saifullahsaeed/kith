import { describe, expect, it, vi } from "vitest";

import { TALK_KEY, talkKeys } from "./keys";
import type { Talk } from "./talk";

function fakeTalk(busy = false) {
  return {
    press: vi.fn(),
    release: vi.fn(),
    interrupt: vi.fn(),
    blur: vi.fn(),
    escape: vi.fn(() => busy),
    isBusy: vi.fn(() => busy),
  };
}

function key(code: string, extra: Partial<KeyboardEvent> = {}) {
  return {
    code,
    key: code === TALK_KEY ? "Alt" : code === "Escape" ? "Escape" : code,
    repeat: false,
    metaKey: false,
    ctrlKey: false,
    shiftKey: false,
    isComposing: false,
    preventDefault: vi.fn(),
    stopPropagation: vi.fn(),
    ...extra,
  };
}

function wire(front: ReturnType<typeof fakeTalk> | null, others: ReturnType<typeof fakeTalk>[] = []) {
  const all = [...(front ? [front] : []), ...others];
  return talkKeys(
    () => front as unknown as Talk | null,
    () => (all.find((one) => one.isBusy()) ?? null) as unknown as Talk | null,
    () => all as unknown as Talk[],
  );
}

describe("holding right ⌥", () => {
  it("presses on the way down and releases on the way up", () => {
    const talk = fakeTalk();
    const keys = wire(talk);
    keys.keydown(key(TALK_KEY));
    expect(talk.press).toHaveBeenCalledWith("key");
    keys.keyup(key(TALK_KEY));
    expect(talk.release).toHaveBeenCalledWith("key");
  });

  it("ignores key repeat — a held key fires keydown over and over", () => {
    const talk = fakeTalk();
    const keys = wire(talk);
    keys.keydown(key(TALK_KEY));
    keys.keydown(key(TALK_KEY, { repeat: true }));
    keys.keydown(key(TALK_KEY, { repeat: true }));
    expect(talk.press).toHaveBeenCalledOnce();
  });

  it("a release that never arrived does not lock the key: the next press starts afresh", () => {
    const talk = fakeTalk();
    const keys = wire(talk);
    keys.keydown(key(TALK_KEY));
    // keyup lost
    keys.keydown(key(TALK_KEY));
    expect(talk.interrupt).toHaveBeenCalledOnce();
    expect(talk.press).toHaveBeenCalledTimes(2);
    keys.keyup(key(TALK_KEY));
    expect(talk.release).toHaveBeenCalledOnce();
  });

  it("left ⌥ is not the talk key", () => {
    const talk = fakeTalk();
    wire(talk).keydown(key("AltLeft"));
    expect(talk.press).not.toHaveBeenCalled();
  });

  it("is not a talk when part of a ⌘, ⌃ or ⇧ chord", () => {
    const talk = fakeTalk();
    const keys = wire(talk);
    keys.keydown(key(TALK_KEY, { metaKey: true }));
    keys.keydown(key(TALK_KEY, { ctrlKey: true }));
    keys.keydown(key(TALK_KEY, { shiftKey: true }));
    expect(talk.press).not.toHaveBeenCalled();
  });

  it("turns into a chord when another key comes while it is held", () => {
    const talk = fakeTalk();
    const keys = wire(talk);
    keys.keydown(key(TALK_KEY));
    keys.keydown(key("ArrowLeft"));
    expect(talk.interrupt).toHaveBeenCalledOnce();
    keys.keyup(key(TALK_KEY));
    expect(talk.release).not.toHaveBeenCalled();
  });

  it("does nothing with no chat in front", () => {
    const keys = wire(null);
    expect(() => {
      keys.keydown(key(TALK_KEY));
      keys.keyup(key(TALK_KEY));
    }).not.toThrow();
  });

  it("releases the chat it pressed, even if another came to the front meanwhile", () => {
    const first = fakeTalk();
    let front = first;
    const second = fakeTalk();
    const keys = talkKeys(
      () => front as unknown as Talk,
      () => null,
      () => [first, second] as unknown as Talk[],
    );
    keys.keydown(key(TALK_KEY));
    front = second;
    keys.keyup(key(TALK_KEY));
    expect(first.release).toHaveBeenCalledOnce();
    expect(second.release).not.toHaveBeenCalled();
  });
});

describe("Esc", () => {
  it("cancels what is under way, and is kept from the composer, where it would stop the turn", () => {
    const talk = fakeTalk(true);
    const keys = wire(talk);
    const escape = key("Escape");
    keys.keydown(escape);
    expect(talk.escape).toHaveBeenCalledOnce();
    expect(escape.preventDefault).toHaveBeenCalled();
    expect(escape.stopPropagation).toHaveBeenCalled();
  });

  it("is left alone when nothing is under way", () => {
    const talk = fakeTalk(false);
    const escape = key("Escape");
    wire(talk).keydown(escape);
    expect(escape.preventDefault).not.toHaveBeenCalled();
    expect(escape.stopPropagation).not.toHaveBeenCalled();
  });
});

describe("the window losing focus", () => {
  it("tells every talk, and forgets the held key whose release will never come", () => {
    const talk = fakeTalk();
    const other = fakeTalk();
    const keys = wire(talk, [other]);
    keys.keydown(key(TALK_KEY));
    keys.blur();
    expect(talk.blur).toHaveBeenCalledOnce();
    expect(other.blur).toHaveBeenCalledOnce();
    keys.keyup(key(TALK_KEY));
    expect(talk.release).not.toHaveBeenCalled();
  });
});

describe("choosing the key", () => {
  function wired(code: string) {
    const talk = fakeTalk();
    const keys = talkKeys(
      () => talk as unknown as Talk,
      () => null,
      () => [talk] as unknown as Talk[],
      () => code,
    );
    return { talk, keys };
  }

  it("the chosen key talks and right ⌥ no longer does", () => {
    const { talk, keys } = wired("MetaRight");
    keys.keydown(key("AltRight", { altKey: true } as Partial<KeyboardEvent>));
    expect(talk.press).not.toHaveBeenCalled();
    // ⌘ sets `metaKey` on its own keydown, which must not read as "part of a chord".
    keys.keydown(key("MetaRight", { metaKey: true }));
    expect(talk.press).toHaveBeenCalledWith("key");
    keys.keyup(key("MetaRight"));
    expect(talk.release).toHaveBeenCalledWith("key");
  });

  it("is still not a talk when another modifier is already down", () => {
    const { talk, keys } = wired("ControlLeft");
    keys.keydown(key("ControlLeft", { ctrlKey: true, shiftKey: true }));
    keys.keydown(key("ControlLeft", { ctrlKey: true, altKey: true } as Partial<KeyboardEvent>));
    expect(talk.press).not.toHaveBeenCalled();
  });

  it("switched off, no key talks", () => {
    const { talk, keys } = wired("");
    keys.keydown(key("AltRight"));
    keys.keydown(key(""));
    expect(talk.press).not.toHaveBeenCalled();
  });

  it("a hold ends on the key that began it, even if the setting changed meanwhile", () => {
    let code = "AltRight";
    const talk = fakeTalk();
    const keys = talkKeys(
      () => talk as unknown as Talk,
      () => null,
      () => [talk] as unknown as Talk[],
      () => code,
    );
    keys.keydown(key("AltRight"));
    code = "MetaRight";
    keys.keyup(key("AltRight"));
    expect(talk.release).toHaveBeenCalledOnce();
  });

  it("is remembered, and anything not on the list is the default", async () => {
    const { setTalkKey, talkKey, talkKeyLabel } = await import("./keys");
    setTalkKey("MetaRight");
    expect(talkKey()).toBe("MetaRight");
    expect(talkKeyLabel()).toBe("right ⌘");
    expect(localStorage.getItem("kith.talk-key")).toBe("MetaRight");
    setTalkKey("KeyA");
    expect(talkKey()).toBe(TALK_KEY);
    setTalkKey("");
    expect(talkKeyLabel()).toBe("");
    setTalkKey(TALK_KEY);
  });
});

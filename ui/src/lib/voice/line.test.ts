import { describe, expect, it, vi } from "vitest";

import { NoLine, type LineSay } from "@/lib/backend/voice";

import {
  AFTER_SPEECH_MS,
  GOODBYE_MS,
  IDLE_END_MS,
  Line,
  MAX_REDIALS,
  PASSED_MS,
  STEADY_MS,
  type LineState,
  type LineTools,
} from "./line";
import type { Wire, WireEvents } from "./wire";
import { fromBase64Pcm, toPcm } from "./wire";

/** A clock and timers the test moves by hand. */
function clock() {
  let now = 1_000;
  const timers: { at: number; run: () => void; live: boolean }[] = [];
  return {
    now: () => now,
    later: (run: () => void, ms: number) => {
      const timer = { at: now + ms, run, live: true };
      timers.push(timer);
      return () => {
        timer.live = false;
      };
    },
    advance(ms: number) {
      now += ms;
      for (const timer of timers.filter((one) => one.live && one.at <= now)) {
        if (!timer.live) continue;
        timer.live = false;
        timer.run();
      }
    },
  };
}

const flush = async () => {
  for (let i = 0; i < 5; i++) await new Promise((resolve) => setTimeout(resolve, 0));
};

type FakeWire = Wire & { said: LineSay[]; muted: boolean; closed: boolean; playing: { item: string; ms: number } | null };

/** A line wired to fakes. Each dial makes a new wire; `wires` keeps them all. */
function setup(options: { interruptible?: boolean; working?: boolean; open?: () => Promise<Wire> } = {}) {
  const time = clock();
  const wires: { wire: FakeWire; events: WireEvents }[] = [];
  const state = { working: options.working ?? false, interruptible: options.interruptible ?? true };
  const tools = {
    work: vi.fn(async (_message: string, _when: "now" | "after") => ({ state: "started" }) as Record<string, unknown>),
    look: vi.fn(() => ({ working: false }) as Record<string, unknown>),
    stop: vi.fn(() => ({ stopped: true }) as Record<string, unknown>),
    answer: vi.fn((_option: number | null, _text: string) => ({ ok: true }) as Record<string, unknown>),
    window: vi.fn((_action: string) => ({ ok: true }) as Record<string, unknown>),
  } satisfies LineTools;
  const ended = vi.fn();
  const unavailable = vi.fn();
  const line = new Line({
    open:
      options.open ??
      (async (events) => {
        const wire: FakeWire = {
          device: "MacBook Pro Microphone",
          said: [],
          muted: false,
          closed: false,
          playing: null,
          level: () => 0.2,
          mute(on) {
            wire.muted = on;
          },
          stop() {
            const cut = wire.playing;
            wire.playing = null;
            return cut;
          },
          say(say) {
            wire.said.push(say);
          },
          close() {
            wire.closed = true;
          },
        };
        wires.push({ wire, events });
        return wire;
      }),
    tools,
    working: () => state.working,
    interruptible: () => state.interruptible,
    ended,
    unavailable,
    now: time.now,
    later: time.later,
  });
  const on = () => {
    const now = line.getState();
    if (now.phase !== "on") throw new Error(`the call is ${now.phase}`);
    return now;
  };
  /** Dial, and have the far end pick up. */
  const pickUp = async () => {
    line.start();
    await flush();
    wires.at(-1)!.events.onOpen();
  };
  return { line, time, wires, tools, ended, unavailable, state, on, pickUp, far: () => wires.at(-1)!.events, wire: () => wires.at(-1)!.wire };
}

describe("placing the call", () => {
  it("is opening until the far end picks up — the microphone alone is not a call", async () => {
    const { line, wires, far } = setup();
    line.start();
    expect(line.getState().phase).toBe("opening");
    await flush();
    expect(wires).toHaveLength(1);
    expect(line.getState().phase).toBe("opening");
    far().onOpen();
    expect(line.getState()).toMatchObject({ phase: "on", muted: false, talking: false, speaking: false });
  });

  it("says a refused microphone the way push to talk does, and voice mode goes off", async () => {
    const { line, ended, unavailable } = setup({
      open: () => Promise.reject(new DOMException("denied", "NotAllowedError")),
    });
    line.start();
    await flush();
    const state = line.getState() as Extract<LineState, { phase: "off" }>;
    expect(state.phase).toBe("off");
    expect(state.note?.tone).toBe("error");
    expect(ended).toHaveBeenCalledOnce();
    expect(unavailable).not.toHaveBeenCalled();
  });

  it("with no line to be had, says so and leaves voice mode on for the other way", async () => {
    const { line, ended, unavailable } = setup({ open: () => Promise.reject(new NoLine()) });
    line.start();
    await flush();
    expect(line.getState()).toEqual({ phase: "off", note: null });
    expect(unavailable).toHaveBeenCalledWith("none");
    expect(ended).not.toHaveBeenCalled();
  });

  it("a key that may not place calls is the same, with the status it was refused with", async () => {
    const { line, far, wire, unavailable, ended } = setup();
    line.start();
    await flush();
    far().onClosed("refused", 403);
    expect(unavailable).toHaveBeenCalledWith("refused 403");
    expect(wire().closed).toBe(true);
    expect(line.getState().phase).toBe("off");
    expect(ended).not.toHaveBeenCalled();
  });

  it("ended while the microphone was still being asked for, the wire that arrives is closed", async () => {
    let arrive!: (wire: Wire) => void;
    const late = new Promise<Wire>((resolve) => {
      arrive = resolve;
    });
    const { line } = setup({ open: () => late });
    line.start();
    line.end();
    const wire = { close: vi.fn() } as unknown as Wire;
    arrive(wire);
    await flush();
    expect(wire.close).toHaveBeenCalledOnce();
    expect(line.getState().phase).toBe("off");
  });
});

describe("talking", () => {
  it("shows that he hears you, and what he is saying back", async () => {
    const { pickUp, far, on } = setup();
    await pickUp();
    far().onSpeech(true);
    expect(on().talking).toBe(true);
    far().onSpeech(false);
    far().onSpeaking(true);
    far().onWords("item_1", "On ");
    far().onWords("item_1", "it.");
    expect(on()).toMatchObject({ talking: false, speaking: true, words: "On it." });
    far().onWords("item_2", "Done.");
    expect(on().words).toBe("Done.");
    far().onSpeaking(false);
    expect(on()).toMatchObject({ speaking: false, words: "" });
  });

  it("talking over him empties the speaker and tells the far end how much was heard", async () => {
    const { pickUp, far, wire } = setup();
    await pickUp();
    far().onSpeaking(true);
    wire().playing = { item: "item_1", ms: 1200 };
    far().onSpeech(true);
    expect(wire().playing).toBeNull();
    expect(wire().said).toContainEqual({ kind: "cut", item: "item_1", ms: 1200 });
  });

  it("with talking-over off, the microphone is shut while he speaks and a moment after", async () => {
    const { pickUp, far, wire, time } = setup({ interruptible: false });
    await pickUp();
    far().onSpeaking(true);
    expect(wire().muted).toBe(true);
    wire().playing = { item: "item_1", ms: 500 };
    far().onSpeech(true);
    expect(wire().playing).not.toBeNull();
    far().onSpeaking(false);
    expect(wire().muted).toBe(true);
    time.advance(AFTER_SPEECH_MS);
    expect(wire().muted).toBe(false);
  });

  it("esc stops his voice, and is not taken when he is not speaking", async () => {
    const { line, pickUp, far, wire } = setup();
    await pickUp();
    expect(line.escape()).toBe(false);
    far().onSpeaking(true);
    wire().playing = { item: "item_1", ms: 300 };
    expect(line.escape()).toBe(true);
    expect(wire().said).toEqual([
      { kind: "cut", item: "item_1", ms: 300 },
      { kind: "hush" },
    ]);
  });

  it("muted, silence goes up and nothing he hears counts as you talking", async () => {
    const { line, pickUp, far, wire, on } = setup();
    await pickUp();
    line.toggleMute();
    expect(wire().muted).toBe(true);
    far().onSpeech(true);
    expect(on()).toMatchObject({ muted: true, talking: false });
    line.toggleMute();
    expect(wire().muted).toBe(false);
  });
});

describe("the tools", () => {
  it("work is handed to the session, answered, and shown in the bar for a while", async () => {
    const { pickUp, far, wire, tools, on, time } = setup();
    await pickUp();
    far().onCall({ id: "call_1", name: "work", arguments: { message: " add a dark mode toggle ", when: "now" } });
    await flush();
    expect(tools.work).toHaveBeenCalledWith("add a dark mode toggle", "now");
    expect(wire().said).toEqual([{ kind: "result", id: "call_1", output: JSON.stringify({ state: "started" }) }]);
    expect(on().passed).toEqual({ text: "add a dark mode toggle", how: "started" });
    time.advance(PASSED_MS);
    expect(on().passed).toBeNull();
  });

  it("work with nothing in it is not passed on, and the voice is told to ask again", async () => {
    const { pickUp, far, wire, tools } = setup();
    await pickUp();
    far().onCall({ id: "call_1", name: "work", arguments: { message: "  " } });
    await flush();
    expect(tools.work).not.toHaveBeenCalled();
    expect(JSON.parse((wire().said[0] as { output: string }).output)).toMatchObject({ ok: false });
  });

  it("when is 'after' only when it says so", async () => {
    const { pickUp, far, tools } = setup();
    await pickUp();
    far().onCall({ id: "a", name: "work", arguments: { message: "then run the tests", when: "after" } });
    far().onCall({ id: "b", name: "work", arguments: { message: "use the other file", when: "soon" } });
    await flush();
    expect(tools.work.mock.calls.map((call) => call[1])).toEqual(["after", "now"]);
  });

  it("look, stop and answer go to the chat and come back as they are", async () => {
    const { pickUp, far, wire, tools } = setup();
    await pickUp();
    far().onCall({ id: "a", name: "look", arguments: {} });
    far().onCall({ id: "b", name: "stop_work", arguments: {} });
    far().onCall({ id: "c", name: "answer", arguments: { option: 2 } });
    far().onCall({ id: "d", name: "answer", arguments: { text: " the newer one " } });
    await flush();
    expect(tools.look).toHaveBeenCalledOnce();
    expect(tools.stop).toHaveBeenCalledOnce();
    expect(tools.answer.mock.calls).toEqual([
      [2, ""],
      [null, "the newer one"],
    ]);
    expect(wire().said.map((one) => (one as { id: string }).id)).toEqual(["a", "b", "c", "d"]);
  });

  it("a tool that throws is answered with why, so the voice is never left waiting", async () => {
    const { pickUp, far, wire, tools } = setup();
    tools.look.mockImplementation(() => {
      throw new Error("the chat went away");
    });
    await pickUp();
    far().onCall({ id: "a", name: "look", arguments: {} });
    await flush();
    expect(JSON.parse((wire().said[0] as { output: string }).output)).toEqual({ ok: false, note: "the chat went away" });
  });

  it("a tool it has not got is said to be none — there is none for a permission", async () => {
    const { pickUp, far, wire } = setup();
    await pickUp();
    far().onCall({ id: "a", name: "allow", arguments: {} });
    await flush();
    expect(JSON.parse((wire().said[0] as { output: string }).output)).toMatchObject({ ok: false });
  });

  it("ending the call waits for the goodbye to be heard", async () => {
    const { line, pickUp, far, wire, tools, ended } = setup();
    await pickUp();
    far().onCall({ id: "a", name: "window", arguments: { action: "end_call" } });
    await flush();
    expect(tools.window).not.toHaveBeenCalled();
    expect(wire().said).toHaveLength(1);
    expect(line.getState().phase).toBe("on");
    far().onSpeaking(true);
    far().onSpeaking(false);
    expect(line.getState().phase).toBe("off");
    expect(ended).toHaveBeenCalledOnce();
  });

  it("and ends anyway if the goodbye never comes", async () => {
    const { line, pickUp, far, time, ended } = setup();
    await pickUp();
    far().onCall({ id: "a", name: "window", arguments: { action: "end_call" } });
    await flush();
    time.advance(GOODBYE_MS);
    expect(line.getState().phase).toBe("off");
    expect(ended).toHaveBeenCalledOnce();
  });

  it("the other window actions go to the window", async () => {
    const { pickUp, far, tools } = setup();
    await pickUp();
    far().onCall({ id: "a", name: "window", arguments: { action: "new_chat" } });
    await flush();
    expect(tools.window).toHaveBeenCalledWith("new_chat");
  });
});

describe("what he is told", () => {
  it("news to speak of and news only to know go up as such", async () => {
    const { line, pickUp, wire } = setup();
    await pickUp();
    line.say("The work has finished.");
    line.know("They allowed it.");
    expect(wire().said).toEqual([
      { kind: "tell", text: "The work has finished.", speak: true },
      { kind: "tell", text: "They allowed it.", speak: false },
    ]);
  });

  it("nothing is told to a call nobody has picked up", async () => {
    const { line, wire } = setup();
    line.start();
    await flush();
    line.say("The work has finished.");
    expect(wire().said).toEqual([]);
  });
});

describe("the call ending", () => {
  it("one that drops is placed again without being asked", async () => {
    const { pickUp, far, wires, line, ended } = setup();
    await pickUp();
    const first = wires[0]!.wire;
    far().onClosed("limit", 0);
    expect(first.closed).toBe(true);
    expect(line.getState().phase).toBe("opening");
    await flush();
    expect(wires).toHaveLength(2);
    far().onOpen();
    expect(line.getState().phase).toBe("on");
    expect(ended).not.toHaveBeenCalled();
  });

  it("one that keeps dropping is given up on, and says so", async () => {
    const { pickUp, far, wires, line, ended } = setup();
    await pickUp();
    for (let i = 0; i < MAX_REDIALS; i++) {
      far().onClosed("dropped", 0);
      await flush();
      far().onOpen();
    }
    expect(wires).toHaveLength(MAX_REDIALS + 1);
    far().onClosed("dropped", 0);
    const state = line.getState() as Extract<LineState, { phase: "off" }>;
    expect(state.phase).toBe("off");
    expect(state.note?.tone).toBe("error");
    expect(ended).toHaveBeenCalledOnce();
  });

  it("a long call that drops now and then is not one that keeps dropping", async () => {
    const { pickUp, far, wires, line, time } = setup({ working: true });
    await pickUp();
    for (let i = 0; i < MAX_REDIALS + 2; i++) {
      time.advance(STEADY_MS + 1);
      far().onClosed("limit", 0);
      await flush();
      far().onOpen();
    }
    expect(line.getState().phase).toBe("on");
    expect(wires).toHaveLength(MAX_REDIALS + 3);
  });

  it("taken by another window, it ends here and says why", async () => {
    const { pickUp, far, line, ended } = setup();
    await pickUp();
    far().onClosed("replaced", 0);
    const state = line.getState() as Extract<LineState, { phase: "off" }>;
    expect(state.note?.text).toMatch(/another window/);
    expect(ended).toHaveBeenCalledOnce();
  });

  it("the microphone going away ends it", async () => {
    const { pickUp, far, line, wire, ended } = setup();
    await pickUp();
    far().onLost();
    expect(line.getState().phase).toBe("off");
    expect(wire().closed).toBe(true);
    expect(ended).toHaveBeenCalledOnce();
  });

  it("five quiet minutes with nothing running is a forgotten open mic", async () => {
    const { pickUp, line, time, ended } = setup();
    await pickUp();
    time.advance(IDLE_END_MS);
    expect(line.getState().phase).toBe("off");
    expect(ended).toHaveBeenCalledOnce();
  });

  it("but not while he is working, however quiet it is", async () => {
    const { pickUp, line, time, state } = setup({ working: true });
    await pickUp();
    time.advance(IDLE_END_MS);
    time.advance(IDLE_END_MS);
    expect(line.getState().phase).toBe("on");
    state.working = false;
    time.advance(IDLE_END_MS);
    expect(line.getState().phase).toBe("off");
  });

  it("and talking starts the five minutes again", async () => {
    const { pickUp, far, line, time } = setup();
    await pickUp();
    time.advance(IDLE_END_MS - 1_000);
    far().onSpeech(true);
    far().onSpeech(false);
    time.advance(IDLE_END_MS - 1_000);
    expect(line.getState().phase).toBe("on");
  });

  it("events from a call that is over change nothing", async () => {
    const { pickUp, far, line } = setup();
    await pickUp();
    const old = far();
    line.end();
    old.onSpeaking(true);
    old.onOpen();
    old.onClosed("dropped", 0);
    expect(line.getState()).toEqual({ phase: "off", note: null });
  });
});

describe("the samples", () => {
  it("go up as 16-bit at the far end's rate, clipped rather than wrapped", () => {
    const pcm = toPcm(new Float32Array([0, 0.5, -0.5, 2, -2]), 24000, 24000);
    expect(Array.from(pcm)).toEqual([0, 16383, -16384, 32767, -32768]);
  });

  it("from a microphone at another rate, there are as many as the far end expects", () => {
    const second = new Float32Array(48000).fill(0.25);
    const pcm = toPcm(second, 48000, 24000);
    expect(pcm).toHaveLength(24000);
    expect(pcm[100]).toBe(Math.trunc(0.25 * 0x7fff));
  });

  it("come down as base64 and are played as what was sent", () => {
    const sent = new Int16Array([0, 16384, -16384, 32767, -32768]);
    const base64 = btoa(String.fromCharCode(...new Uint8Array(sent.buffer)));
    expect(Array.from(fromBase64Pcm(base64))).toEqual([0, 0.5, -0.5, 32767 / 32768, -1]);
    expect(fromBase64Pcm("not base64!")).toHaveLength(0);
  });
});

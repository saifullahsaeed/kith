import { describe, expect, it, vi } from "vitest";

import { AFTER_SPEECH_MS, Call, HOLD_MS, IDLE_END_MS, type CallState } from "./call";
import type { VoiceCommand } from "./commands";
import type { Ear, EarEvents } from "./ear";
import type { Take } from "./talk";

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

function deferred<T>() {
  let resolve!: (value: T) => void;
  let reject!: (error: unknown) => void;
  const promise = new Promise<T>((res, rej) => {
    resolve = res;
    reject = rej;
  });
  return { promise, resolve, reject };
}

const flush = async () => {
  for (let i = 0; i < 5; i++) await new Promise((resolve) => setTimeout(resolve, 0));
};

const take: Take = { audio: new Blob(["wav"], { type: "audio/wav" }), ms: 2_000, peak: 0.2 };

/** A call wired to fakes, with every handle a test wants to pull on. */
function setup(options: { interruptible?: boolean } = {}) {
  const time = clock();
  let events!: EarEvents;
  const ear = { device: "MacBook Pro Microphone", paused: false, closed: false, level: () => 0.3 } as Ear & {
    paused: boolean;
    closed: boolean;
  };
  ear.pause = () => {
    ear.paused = true;
  };
  ear.resume = () => {
    ear.paused = false;
  };
  ear.close = () => {
    ear.closed = true;
  };
  ear.setEndMs = () => {};
  const mic = deferred<Ear>();
  /** One transcript per utterance, resolved by the test in whatever order it likes. */
  const words: ReturnType<typeof deferred<string>>[] = [];
  const transcribe = vi.fn((_audio: Blob, signal: AbortSignal) => {
    const one = deferred<string>();
    signal.addEventListener("abort", () => one.reject(new DOMException("aborted", "AbortError")));
    words.push(one);
    return one.promise;
  });
  const voices: { text: string; done: () => void; signal: AbortSignal }[] = [];
  const speak = vi.fn((text: string, signal: AbortSignal) => {
    return new Promise<void>((resolve) => {
      voices.push({ text, done: resolve, signal });
      signal.addEventListener("abort", () => resolve());
    });
  });
  const situation = { running: false, permission: false, options: [] as string[], question: false };
  const send = vi.fn();
  const keep = vi.fn();
  const ended = vi.fn();
  const run = vi.fn((command: VoiceCommand): string | null => `ran ${command.kind}`);
  const call = new Call({
    openEar: (given) => {
      events = given;
      return mic.promise;
    },
    transcribe,
    situation: () => situation,
    run,
    send,
    keep,
    speak,
    interruptible: () => options.interruptible ?? false,
    ended,
    now: time.now,
    later: time.later,
  });
  const on = () => call.getState() as Extract<CallState, { phase: "on" }>;
  return {
    call,
    time,
    ear,
    situation,
    transcribe,
    speak,
    voices,
    send,
    keep,
    ended,
    run,
    on,
    async open() {
      call.start();
      mic.resolve(ear);
      await flush();
    },
    /** The microphone arrives, for a call started (and perhaps ended) by the test itself. */
    arrive: async () => {
      mic.resolve(ear);
      await flush();
    },
    refuse: async (error: unknown) => {
      call.start();
      mic.reject(error);
      await flush();
    },
    /** You say something and pause; the words come back as `text`. */
    async say(text: string) {
      events.onStart();
      events.onUtterance(take);
      await flush();
      words.at(-1)?.resolve(text);
      await flush();
    },
    startTalking: () => events.onStart(),
    stopTalking: () => events.onUtterance(take),
    noise: () => {
      events.onStart();
      events.onDiscard();
    },
    lose: () => events.onLost(),
    words,
  };
}

describe("a call: you talk, a pause sends it", () => {
  it("opens the microphone and listens", async () => {
    const t = setup();
    t.call.start();
    expect(t.call.getState().phase).toBe("opening");
    await t.open();
    expect(t.on()).toMatchObject({ phase: "on", device: "MacBook Pro Microphone", talking: false, pending: null });
  });

  it("what you said is shown, held a moment, and sent", async () => {
    const t = setup();
    await t.open();
    await t.say("Run the tests again.");
    expect(t.on().pending?.text).toBe("Run the tests again.");
    expect(t.on().pending?.until).toBe(t.time.now() + HOLD_MS);
    expect(t.send).not.toHaveBeenCalled();
    t.time.advance(HOLD_MS);
    expect(t.send).toHaveBeenCalledWith("Run the tests again.");
    expect(t.on().pending).toBeNull();
  });

  it("talking again before it goes means there is more: one message, not two", async () => {
    const t = setup();
    await t.open();
    await t.say("Rename the helper");
    t.time.advance(HOLD_MS - 100);
    t.startTalking();
    expect(t.on().pending?.until).toBeNull();
    t.time.advance(HOLD_MS * 3);
    expect(t.send).not.toHaveBeenCalled();
    t.stopTalking();
    await flush();
    t.words.at(-1)?.resolve("and update its tests.");
    await flush();
    t.time.advance(HOLD_MS);
    expect(t.send).toHaveBeenCalledTimes(1);
    expect(t.send).toHaveBeenCalledWith("Rename the helper and update its tests.");
  });

  it("two halves land in the order they were said, whichever transcript is back first", async () => {
    const t = setup();
    await t.open();
    t.startTalking();
    t.stopTalking();
    t.startTalking();
    t.stopTalking();
    await flush();
    // Written down one at a time, so the second is not even asked for until the first is back.
    expect(t.transcribe).toHaveBeenCalledTimes(1);
    t.words[0]?.resolve("First half");
    await flush();
    expect(t.send).not.toHaveBeenCalled();
    t.words[1]?.resolve("second half.");
    await flush();
    t.time.advance(HOLD_MS);
    expect(t.send).toHaveBeenCalledWith("First half second half.");
  });

  it("a noise is nothing, and does not hold up words already waiting for long", async () => {
    const t = setup();
    await t.open();
    await t.say("Commit it.");
    t.noise();
    expect(t.on().pending?.until).not.toBeNull();
    t.time.advance(HOLD_MS);
    expect(t.send).toHaveBeenCalledWith("Commit it.");
  });

  it("nothing heard is nothing sent", async () => {
    const t = setup();
    await t.open();
    await t.say("   ");
    t.time.advance(HOLD_MS * 2);
    expect(t.send).not.toHaveBeenCalled();
    expect(t.on().pending).toBeNull();
  });

  it("a transcript that failed is said, and the call goes on", async () => {
    const t = setup();
    await t.open();
    t.startTalking();
    t.stopTalking();
    await flush();
    t.words[0]?.reject(new Error("OpenRouter took too long to transcribe that. Try again."));
    await flush();
    expect(t.on().note).toEqual({ text: "OpenRouter took too long to transcribe that. Try again.", tone: "error" });
    await t.say("Still here.");
    t.time.advance(HOLD_MS);
    expect(t.send).toHaveBeenCalledWith("Still here.");
  });

  it("Esc drops the words about to go", async () => {
    const t = setup();
    await t.open();
    await t.say("Delete the branch.");
    expect(t.call.escape()).toBe(true);
    t.time.advance(HOLD_MS * 2);
    expect(t.send).not.toHaveBeenCalled();
    expect(t.on().note?.text).toBe("Not sent.");
    expect(t.call.escape()).toBe(false);
  });
});

describe("words for the window", () => {
  it("a command is carried out and never sent to him", async () => {
    const t = setup();
    await t.open();
    t.situation.running = true;
    await t.say("Stop.");
    expect(t.run).toHaveBeenCalledWith({ kind: "stop" });
    expect(t.on().note?.text).toBe("ran stop");
    t.time.advance(HOLD_MS * 2);
    expect(t.send).not.toHaveBeenCalled();
  });

  it("scratch that drops what was waiting, and send it sends it now", async () => {
    const t = setup();
    await t.open();
    await t.say("Force push to main.");
    await t.say("Scratch that.");
    t.time.advance(HOLD_MS * 2);
    expect(t.send).not.toHaveBeenCalled();
    expect(t.on().pending).toBeNull();

    await t.say("Push to the branch.");
    t.startTalking();
    t.stopTalking();
    await flush();
    t.words.at(-1)?.resolve("Send it.");
    await flush();
    expect(t.send).toHaveBeenCalledWith("Push to the branch.");
    t.time.advance(HOLD_MS * 2);
    expect(t.send).toHaveBeenCalledTimes(1);
  });

  it("a command said while words wait leaves the words to go", async () => {
    const t = setup();
    await t.open();
    await t.say("Then run the linter.");
    await t.say("Fold.");
    expect(t.run).toHaveBeenCalledWith({ kind: "fold" });
    t.time.advance(HOLD_MS);
    expect(t.send).toHaveBeenCalledWith("Then run the linter.");
  });

  it("voice mode off ends the call and says so to whoever holds the mode", async () => {
    const t = setup();
    await t.open();
    await t.say("Voice mode off.");
    expect(t.call.getState().phase).toBe("off");
    expect(t.ear.closed).toBe(true);
    expect(t.ended).toHaveBeenCalledTimes(1);
  });
});

describe("his voice", () => {
  it("is read out with the ear closed, and the ear opens a moment after he stops", async () => {
    const t = setup();
    await t.open();
    t.call.say("Done. All twelve pass.");
    expect(t.on().speaking).toBe(true);
    expect(t.ear.paused).toBe(true);
    t.voices[0]?.done();
    await flush();
    expect(t.on().speaking).toBe(false);
    expect(t.ear.paused).toBe(true);
    t.time.advance(AFTER_SPEECH_MS);
    expect(t.ear.paused).toBe(false);
  });

  it("Esc stops him", async () => {
    const t = setup();
    await t.open();
    t.call.say("A long explanation.");
    expect(t.call.escape()).toBe(true);
    expect(t.voices[0]?.signal.aborted).toBe(true);
    expect(t.on().speaking).toBe(false);
  });

  it("does not talk over you: a reply that lands while you speak stays on screen", async () => {
    const t = setup();
    await t.open();
    t.startTalking();
    t.call.say("Done.");
    expect(t.speak).not.toHaveBeenCalled();
    expect(t.on().speaking).toBe(false);
    t.stopTalking();
    await flush();
    t.words.at(-1)?.resolve("Say that again.");
    await flush();
    expect(t.speak).toHaveBeenCalledWith("Done.", expect.anything());
  });

  it("with interrupting on, talking over him stops him and 'stop' meant his voice", async () => {
    const t = setup({ interruptible: true });
    await t.open();
    t.situation.running = true;
    t.call.say("He wants to run a command. Say allow, or deny.");
    expect(t.ear.paused).toBe(false);
    t.startTalking();
    expect(t.voices[0]?.signal.aborted).toBe(true);
    t.stopTalking();
    await flush();
    t.words.at(-1)?.resolve("Stop.");
    await flush();
    // Not the turn: he was speaking when it was said.
    expect(t.run).not.toHaveBeenCalled();
  });

  it("muted, nothing is heard, and unmuting listens again", async () => {
    const t = setup();
    await t.open();
    t.call.toggleMute();
    expect(t.on().muted).toBe(true);
    expect(t.ear.paused).toBe(true);
    t.call.toggleMute();
    expect(t.ear.paused).toBe(false);
  });
});

describe("ending", () => {
  it("words that had not gone are handed back, not lost and not sent", async () => {
    const t = setup();
    await t.open();
    await t.say("Half a thought");
    t.call.end();
    t.time.advance(HOLD_MS * 2);
    expect(t.send).not.toHaveBeenCalled();
    expect(t.keep).toHaveBeenCalledWith("Half a thought");
    expect(t.ear.closed).toBe(true);
    // Ended from outside: the mode's keeper already knows.
    expect(t.ended).not.toHaveBeenCalled();
  });

  it("a transcript that lands after the call ended goes nowhere", async () => {
    const t = setup();
    await t.open();
    t.startTalking();
    t.stopTalking();
    await flush();
    t.call.end();
    t.words[0]?.resolve("Too late.");
    await flush();
    t.time.advance(HOLD_MS * 2);
    expect(t.send).not.toHaveBeenCalled();
    expect(t.keep).not.toHaveBeenCalled();
  });

  it("a microphone that is refused says what to do about it", async () => {
    const t = setup();
    await t.refuse(new DOMException("denied", "NotAllowedError"));
    const state = t.call.getState();
    expect(state.phase).toBe("off");
    expect(state.phase === "off" && state.note?.text).toContain("Privacy & Security");
    expect(t.ended).toHaveBeenCalledTimes(1);
  });

  it("ended while the microphone was still opening closes it when it arrives", async () => {
    const t = setup();
    t.call.start();
    t.call.end();
    await t.arrive();
    expect(t.ear.closed).toBe(true);
    expect(t.call.getState().phase).toBe("off");
  });

  it("a microphone that goes away ends the call", async () => {
    const t = setup();
    await t.open();
    t.lose();
    expect(t.call.getState()).toEqual({
      phase: "off",
      note: { text: "The microphone went away, so voice mode ended.", tone: "error" },
    });
    expect(t.ended).toHaveBeenCalledTimes(1);
  });

  it("five quiet minutes with him idle is a forgotten microphone", async () => {
    const t = setup();
    await t.open();
    t.time.advance(IDLE_END_MS);
    expect(t.call.getState().phase).toBe("off");
    expect(t.ear.closed).toBe(true);
    expect(t.ended).toHaveBeenCalledTimes(1);
  });

  it("quiet while he works is not forgotten", async () => {
    const t = setup();
    await t.open();
    t.situation.running = true;
    t.time.advance(IDLE_END_MS);
    t.time.advance(IDLE_END_MS);
    expect(t.call.getState().phase).toBe("on");
    t.situation.running = false;
    t.time.advance(IDLE_END_MS);
    expect(t.call.getState().phase).toBe("off");
  });
});

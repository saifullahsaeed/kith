import { describe, expect, it, vi } from "vitest";

import { MAX_MS, NOTE_MS, SEND_DELAY_MS, SILENT_BELOW, TAP_MS, Talk, micProblem, type Recording, type Take } from "./talk";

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

const flush = () => new Promise((resolve) => setTimeout(resolve, 0));

const speech: Take = { audio: new Blob(["wav"], { type: "audio/wav" }), ms: 2_000, peak: 0.2 };

/** A talk wired to fakes, with every handle a test wants to pull on. */
function setup(options: { draft?: string; take?: Take; heard?: string } = {}) {
  const time = clock();
  let box = options.draft ?? "";
  const recording = {
    device: "MacBook Pro Microphone",
    cancelled: 0,
    level: () => 0.3,
    stop: vi.fn(async () => options.take ?? speech),
    cancel() {
      this.cancelled++;
    },
  } satisfies Recording & { cancelled: number };
  let mic = deferred<Recording>();
  let words = deferred<string>();
  const transcribe = vi.fn((_audio: Blob, signal: AbortSignal) => {
    signal.addEventListener("abort", () => words.reject(new DOMException("aborted", "AbortError")));
    return words.promise;
  });
  const send = vi.fn();
  const talk = new Talk({
    openMic: () => mic.promise,
    transcribe,
    draft: () => box,
    put: (text) => {
      box = text;
    },
    send,
    now: time.now,
    later: time.later,
  });
  return {
    talk,
    time,
    recording,
    transcribe,
    send,
    box: () => box,
    type: (text: string) => {
      box = text;
    },
    /** The mic opens. */
    async open() {
      mic.resolve(recording);
      await flush();
    },
    async refuse(error: unknown) {
      mic.reject(error);
      await flush();
    },
    async hear(text = options.heard ?? "open thread.tsx") {
      await flush();
      words.resolve(text);
      await flush();
    },
    async fail(error: unknown) {
      await flush();
      words.reject(error);
      await flush();
    },
    phase: () => talk.getState().phase,
    note: () => {
      const state = talk.getState();
      return state.phase === "idle" ? state.note : null;
    },
    reset() {
      mic = deferred<Recording>();
      words = deferred<string>();
    },
  };
}

/** Hold the key, speak for `ms`, let go. */
async function hold(t: ReturnType<typeof setup>, ms = 2_000, via: "key" | "pointer" = "key") {
  t.talk.press(via);
  await t.open();
  t.time.advance(ms);
  t.talk.release(via);
}

describe("hold, speak, let go", () => {
  it("puts the words in the box, then sends them after a moment you can read them in", async () => {
    const t = setup();
    await hold(t);
    expect(t.phase()).toBe("hearing");
    await t.hear("open thread.tsx");
    expect(t.box()).toBe("open thread.tsx");
    expect(t.phase()).toBe("sending");
    expect(t.send).not.toHaveBeenCalled();
    t.time.advance(SEND_DELAY_MS);
    expect(t.send).toHaveBeenCalledOnce();
    expect(t.phase()).toBe("idle");
  });

  it("listens only once the mic is open, and says which mic", async () => {
    const t = setup();
    t.talk.press("key");
    expect(t.phase()).toBe("opening");
    await t.open();
    const state = t.talk.getState();
    expect(state.phase === "listening" && state.device).toBe("MacBook Pro Microphone");
  });

  it("the mouse can hold the button the same way", async () => {
    const t = setup();
    await hold(t, 2_000, "pointer");
    await t.hear();
    t.time.advance(SEND_DELAY_MS);
    expect(t.send).toHaveBeenCalledOnce();
  });
});

describe("a draft already in the box", () => {
  it("gets the words added to it, and nothing sends until you say so", async () => {
    const t = setup({ draft: "Look at this:" });
    await hold(t);
    await t.hear("why does it crash");
    expect(t.box()).toBe("Look at this: why does it crash");
    expect(t.phase()).toBe("idle");
    t.time.advance(SEND_DELAY_MS * 5);
    expect(t.send).not.toHaveBeenCalled();
  });
});

describe("taps are not recordings", () => {
  it("a tap of ⌥ closes the mic without a word", async () => {
    const t = setup();
    await hold(t, TAP_MS - 1, "key");
    expect(t.phase()).toBe("idle");
    expect(t.note()).toBeNull();
    expect(t.recording.cancelled).toBe(1);
    expect(t.transcribe).not.toHaveBeenCalled();
  });

  it("a click on the mic button starts it, and a second click sends", async () => {
    const t = setup();
    await hold(t, 50, "pointer");
    const state = t.talk.getState();
    expect(state.phase === "listening" && state.latched).toBe(true);
    t.time.advance(3_000);
    t.talk.press("pointer");
    expect(t.phase()).toBe("hearing");
    t.talk.release("pointer"); // the second click's own release changes nothing
    await t.hear();
    t.time.advance(SEND_DELAY_MS);
    expect(t.send).toHaveBeenCalledOnce();
  });

  it("a quick click while the mic was still opening still starts it", async () => {
    const t = setup();
    t.talk.press("pointer");
    t.time.advance(80);
    t.talk.release("pointer");
    await t.open();
    const state = t.talk.getState();
    expect(state.phase === "listening" && state.latched).toBe(true);
  });

  it("a held key let go before the mic opened says the mic is ready, and records nothing", async () => {
    const t = setup();
    t.talk.press("key");
    t.time.advance(1_500); // macOS asking for the microphone, the first time
    t.talk.release("key");
    await t.open();
    expect(t.phase()).toBe("idle");
    expect(t.note()?.text).toMatch(/ready/);
    expect(t.recording.cancelled).toBe(1);
  });

  it("key repeat while held changes nothing", async () => {
    const t = setup();
    t.talk.press("key");
    await t.open();
    t.talk.press("key");
    t.talk.press("key");
    expect(t.phase()).toBe("listening");
  });
});

describe("Esc, in every phase", () => {
  it("while the mic opens: nothing is recorded, and the mic that opens late is closed", async () => {
    const t = setup();
    t.talk.press("key");
    expect(t.talk.escape()).toBe(true);
    expect(t.phase()).toBe("idle");
    await t.open();
    expect(t.phase()).toBe("idle");
    expect(t.recording.cancelled).toBe(1);
  });

  it("while listening: the recording is thrown away", async () => {
    const t = setup();
    t.talk.press("key");
    await t.open();
    expect(t.talk.escape()).toBe(true);
    expect(t.recording.cancelled).toBe(1);
    t.talk.release("key");
    expect(t.transcribe).not.toHaveBeenCalled();
  });

  it("while it is being heard: the words that arrive later are dropped, not typed", async () => {
    const t = setup();
    await hold(t);
    await flush();
    expect(t.talk.escape()).toBe(true);
    expect(t.phase()).toBe("idle");
    expect(t.transcribe.mock.calls[0]?.[1].aborted).toBe(true);
    await t.hear("too late");
    expect(t.box()).toBe("");
    expect(t.note()).toBeNull();
  });

  it("during the countdown: nothing sends and the words stay in the box to edit", async () => {
    const t = setup();
    await hold(t);
    await t.hear("open thread.tsx");
    expect(t.talk.escape()).toBe(true);
    t.time.advance(SEND_DELAY_MS * 2);
    expect(t.send).not.toHaveBeenCalled();
    expect(t.box()).toBe("open thread.tsx");
    expect(t.note()?.text).toMatch(/Not sent/);
  });

  it("when nothing is under way, Esc is left for whatever else wants it", () => {
    expect(setup().talk.escape()).toBe(false);
  });
});

describe("other keys", () => {
  it("another key while ⌥ is held was a chord: no recording", async () => {
    const t = setup();
    t.talk.press("key");
    await t.open();
    t.time.advance(500);
    t.talk.interrupt();
    expect(t.phase()).toBe("idle");
    expect(t.recording.cancelled).toBe(1);
  });

  it("typing over the countdown stops it and leaves the box to you", async () => {
    const t = setup();
    await hold(t);
    await t.hear("open thread.tsx");
    t.talk.interrupt();
    t.time.advance(SEND_DELAY_MS * 2);
    expect(t.send).not.toHaveBeenCalled();
  });

  it("the box changing under the countdown keeps it from sending", async () => {
    const t = setup();
    await hold(t);
    await t.hear("open thread.tsx");
    t.type("open thread.tsx and also");
    t.time.advance(SEND_DELAY_MS);
    expect(t.send).not.toHaveBeenCalled();
  });

  it("talking again over the countdown keeps the first words and adds the next", async () => {
    const t = setup();
    await hold(t);
    await t.hear("open thread.tsx");
    t.reset();
    await hold(t);
    await t.hear("and the composer");
    expect(t.box()).toBe("open thread.tsx and the composer");
    t.time.advance(SEND_DELAY_MS * 2);
    expect(t.send).not.toHaveBeenCalled();
  });
});

describe("the window losing focus", () => {
  it("ends a held recording — the key's release will never arrive — and does not send", async () => {
    const t = setup();
    t.talk.press("key");
    await t.open();
    t.time.advance(2_000);
    t.talk.blur();
    await t.hear("open thread.tsx");
    expect(t.box()).toBe("open thread.tsx");
    t.time.advance(SEND_DELAY_MS * 2);
    expect(t.send).not.toHaveBeenCalled();
    expect(t.note()?.text).toMatch(/background/);
  });

  it("a recording started with a click keeps listening — it ends with a click, not a release", async () => {
    const t = setup();
    await hold(t, 50, "pointer");
    t.talk.blur();
    const state = t.talk.getState();
    expect(state.phase === "listening" && state.latched).toBe(true);
    t.time.advance(2_000);
    t.talk.press("pointer");
    await t.hear();
    t.time.advance(SEND_DELAY_MS);
    expect(t.send).toHaveBeenCalledOnce();
  });

  it("while the mic is opening, gives up", async () => {
    const t = setup();
    t.talk.press("key");
    t.talk.blur();
    expect(t.phase()).toBe("idle");
    await t.open();
    expect(t.recording.cancelled).toBe(1);
  });

  it("during the countdown, holds the words instead of sending them", async () => {
    const t = setup();
    await hold(t);
    await t.hear();
    t.talk.blur();
    t.time.advance(SEND_DELAY_MS * 2);
    expect(t.send).not.toHaveBeenCalled();
  });

  it("while the words are on their way, lets them land without sending", async () => {
    const t = setup();
    await hold(t);
    t.talk.blur();
    await t.hear("open thread.tsx");
    expect(t.box()).toBe("open thread.tsx");
    t.time.advance(SEND_DELAY_MS * 2);
    expect(t.send).not.toHaveBeenCalled();
  });
});

describe("saying so honestly", () => {
  it("a mic that is refused says where to allow it", async () => {
    const t = setup();
    t.talk.press("key");
    await t.refuse(new DOMException("Permission denied by system", "NotAllowedError"));
    expect(t.note()).toEqual({ tone: "error", text: expect.stringMatching(/Privacy & Security → Microphone/) });
  });

  it("no microphone at all is said as that", async () => {
    const t = setup();
    t.talk.press("pointer");
    await t.refuse(new DOMException("Requested device not found", "NotFoundError"));
    expect(t.note()?.text).toMatch(/No microphone found/);
  });

  it("a mic another app holds is said as that", () => {
    expect(micProblem(new DOMException("Could not start audio source", "NotReadableError"))).toMatch(/Another app/);
  });

  it("silence is never sent to be transcribed — a model handed nothing may invent something", async () => {
    const t = setup({ take: { ...speech, peak: SILENT_BELOW / 2 } });
    await hold(t);
    await flush();
    expect(t.transcribe).not.toHaveBeenCalled();
    expect(t.note()?.text).toMatch(/Nothing came through MacBook Pro Microphone/);
  });

  it("a recording too short to hold a word is not sent either", async () => {
    const t = setup({ take: { ...speech, ms: TAP_MS - 1 } });
    await hold(t);
    await flush();
    expect(t.transcribe).not.toHaveBeenCalled();
    expect(t.note()?.text).toMatch(/Too short/);
  });

  it("no words back is said as that, and nothing is put in the box", async () => {
    const t = setup();
    await hold(t);
    await t.hear("   ");
    expect(t.box()).toBe("");
    expect(t.note()?.text).toMatch(/Didn't catch/);
    expect(t.send).not.toHaveBeenCalled();
  });

  it("the server's own sentence is what a failed transcription shows", async () => {
    const t = setup();
    await hold(t);
    await t.fail(new Error("Couldn't reach OpenRouter to transcribe that. Check the connection."));
    expect(t.note()).toEqual({ tone: "error", text: "Couldn't reach OpenRouter to transcribe that. Check the connection." });
    expect(t.box()).toBe("");
  });

  it("a note clears itself", async () => {
    const t = setup();
    await hold(t);
    await t.hear("");
    expect(t.note()).not.toBeNull();
    t.time.advance(NOTE_MS);
    expect(t.note()).toBeNull();
  });
});

describe("limits and leaving", () => {
  it("five minutes ends the recording and hears what was said", async () => {
    const t = setup();
    t.talk.press("pointer");
    t.time.advance(50);
    t.talk.release("pointer");
    await t.open();
    t.time.advance(MAX_MS);
    expect(t.phase()).toBe("hearing");
  });

  it("leaving the chat mid-recording closes the mic and drops what comes back", async () => {
    const t = setup();
    await hold(t);
    t.talk.dispose();
    await t.hear("open thread.tsx");
    expect(t.box()).toBe("");
    expect(t.send).not.toHaveBeenCalled();
  });
});

describe("words for the window, said into push to talk", () => {
  function wired(command: (text: string) => string | null, draft = "") {
    let box = draft;
    const send = vi.fn();
    const recording: Recording = { device: "mic", level: () => 0.3, stop: async () => speech, cancel() {} };
    let heard!: (text: string) => void;
    const talk = new Talk({
      openMic: async () => recording,
      transcribe: () => new Promise<string>((resolve) => (heard = resolve)),
      draft: () => box,
      put: (text) => {
        box = text;
      },
      send,
      command,
    });
    return { talk, send, box: () => box, hear: (text: string) => heard(text) };
  }

  async function sayInto(t: ReturnType<typeof wired>, text: string) {
    t.talk.press("pointer");
    await flush();
    t.talk.release("pointer");
    t.talk.press("pointer");
    await flush();
    t.hear(text);
    await flush();
  }

  it("a command is carried out, shown, and never reaches the box", async () => {
    const command = vi.fn((text: string) => (text === "Stop." ? "Stopping." : null));
    const t = wired(command);
    await sayInto(t, "Stop.");
    expect(command).toHaveBeenCalledWith("Stop.");
    expect(t.box()).toBe("");
    expect(t.talk.getState()).toEqual({ phase: "idle", note: { text: "Stopping.", tone: "info" } });
    expect(t.send).not.toHaveBeenCalled();
  });

  it("anything else is words for him, as before", async () => {
    const t = wired(() => null);
    await sayInto(t, "Stop using tabs in that file.");
    expect(t.box()).toBe("Stop using tabs in that file.");
    expect(t.talk.getState().phase).toBe("sending");
  });
});

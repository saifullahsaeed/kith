import { afterEach, describe, expect, it, vi } from "vitest";

import {
  noCallOffered,
  refreshVoiceServed,
  setVoiceServedForTest,
  subscribeVoiceServed,
  voiceInputOff,
  voiceServed,
} from "./served";

/**
 * "Off" in the settings has to be real: the mic and voice mode buttons go, and the talk key is
 * an ordinary key. But only when it was *turned* off — a server that is not connected, or one
 * that could not be reached, or one from before the models were settings, keeps its buttons,
 * because pressing one is how a person finds out what voice needs.
 */

const base = { available: true, voices: ["rex"], default: "rex", line: true, hear: true, connected: true };

afterEach(() => {
  setVoiceServedForTest(null);
  vi.unstubAllGlobals();
});

describe("voice input turned off", () => {
  it("is the speech-to-text model left blank", () => {
    setVoiceServedForTest({ ...base, hear: false, line: false, models: { hear: "", speak: "x/tts", call: "x/rt" } });
    expect(voiceInputOff()).toBe(true);
  });

  it("is not a server with no connection", () => {
    setVoiceServedForTest({
      ...base,
      available: false,
      hear: false,
      line: false,
      connected: false,
      models: { hear: "assemblyai/universal-3-6-pro", speak: "x/tts", call: "x/rt" },
    });
    expect(voiceInputOff()).toBe(false);
  });

  it("is not a server that does not say which models are set, nor one not asked yet", () => {
    expect(voiceInputOff()).toBe(false);
    setVoiceServedForTest({ ...base, models: null });
    expect(voiceInputOff()).toBe(false);
  });

  it("is not the call or his voice turned off: the mic still hears", () => {
    setVoiceServedForTest({ ...base, available: false, line: false, models: { hear: "a/stt", speak: "", call: "" } });
    expect(voiceInputOff()).toBe(false);
  });
});

describe("no call to place", () => {
  it("is the server saying so: the call model left blank, or no connection", () => {
    setVoiceServedForTest({ ...base, line: false, models: { hear: "a/stt", speak: "x/tts", call: "" } });
    expect(noCallOffered()).toBe(true);
    setVoiceServedForTest({ ...base, line: true, models: { hear: "a/stt", speak: "x/tts", call: "x/rt" } });
    expect(noCallOffered()).toBe(false);
  });

  it("is never an answer that could not be had: the call is tried, and the refusal decides", async () => {
    expect(noCallOffered()).toBe(false);
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => {
        throw new Error("down");
      }),
    );
    const changed = vi.fn();
    const stop = subscribeVoiceServed(changed);
    await vi.waitFor(() => expect(changed).toHaveBeenCalled());
    expect(voiceServed()?.line).toBe(false);
    expect(noCallOffered()).toBe(false);
    stop();
  });
});

describe("what the server offers", () => {
  it("is asked when first looked at, and again when told to, and says when it changed", async () => {
    let hear = "";
    const fetched = vi.fn(async () => ({
      ok: true,
      json: async () => ({ ...base, hear: Boolean(hear), models: { hear, speak: "x/tts", call: "x/rt" } }),
    }));
    vi.stubGlobal("fetch", fetched);
    const changed = vi.fn();
    const stop = subscribeVoiceServed(changed);
    await vi.waitFor(() => expect(changed).toHaveBeenCalledTimes(1));
    expect(voiceInputOff()).toBe(true);

    // He fills the model back in and saves: the settings page asks again.
    hear = "assemblyai/universal-3-6-pro";
    refreshVoiceServed();
    await vi.waitFor(() => expect(changed).toHaveBeenCalledTimes(2));
    expect(voiceInputOff()).toBe(false);
    expect(voiceServed()?.models?.hear).toBe(hear);
    stop();
  });

  it("an older server's answer reads as hearing whenever it can speak, and never as off", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => ({ ok: true, json: async () => ({ available: true, voices: ["rex"], default: "rex", line: true }) })),
    );
    const changed = vi.fn();
    const stop = subscribeVoiceServed(changed);
    await vi.waitFor(() => expect(changed).toHaveBeenCalled());
    expect(voiceServed()).toMatchObject({ hear: true, connected: true, models: null });
    expect(voiceInputOff()).toBe(false);
    stop();
  });
});

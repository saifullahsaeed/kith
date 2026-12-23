import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import {
  claimVoice,
  HANDOVER_MS,
  markSpoken,
  offerVoice,
  provideWindowAction,
  releaseVoice,
  setVoiceMode,
  takeSpoken,
  voiceCallOn,
  voiceModeOn,
  windowAction,
} from "./mode";

const chatA = { name: "a" };
const chatB = { name: "b" };

describe("which chat has the call", () => {
  beforeEach(() => vi.useFakeTimers());
  afterEach(() => {
    setVoiceMode(false);
    vi.useRealTimers();
  });

  it("the chat it was started in has it", () => {
    setVoiceMode(true, chatA);
    expect(voiceCallOn()).toBe(true);
    // Another chat coming to the front does not take it.
    claimVoice(chatB);
    releaseVoice(chatB);
    vi.advanceTimersByTime(HANDOVER_MS * 2);
    expect(voiceModeOn()).toBe(true);
    expect(voiceCallOn()).toBe(true);
  });

  it("turned on without naming a chat, the one in front takes it", () => {
    setVoiceMode(true);
    expect(voiceCallOn()).toBe(false);
    claimVoice(chatA);
    expect(voiceCallOn()).toBe(true);
    vi.advanceTimersByTime(HANDOVER_MS * 2);
    expect(voiceModeOn()).toBe(true);
  });

  it("turned on with no chat to take it, it turns itself off", () => {
    setVoiceMode(true);
    vi.advanceTimersByTime(HANDOVER_MS);
    expect(voiceModeOn()).toBe(false);
  });

  it("its chat going away hands it to the next one in front", () => {
    setVoiceMode(true, chatA);
    releaseVoice(chatA);
    expect(voiceCallOn()).toBe(false);
    claimVoice(chatB);
    expect(voiceCallOn()).toBe(true);
    vi.advanceTimersByTime(HANDOVER_MS * 2);
    expect(voiceModeOn()).toBe(true);
  });

  it("its chat going away with nothing to follow ends the mode", () => {
    setVoiceMode(true, chatA);
    releaseVoice(chatA);
    // The chat that left cannot take it straight back.
    claimVoice(chatA);
    expect(voiceCallOn()).toBe(false);
    vi.advanceTimersByTime(HANDOVER_MS);
    expect(voiceModeOn()).toBe(false);
  });

  it("offered on and taken by nobody, it comes back", () => {
    setVoiceMode(true, chatA);
    offerVoice(chatA);
    expect(voiceCallOn()).toBe(false);
    vi.advanceTimersByTime(HANDOVER_MS);
    expect(voiceModeOn()).toBe(true);
    expect(voiceCallOn()).toBe(true);
  });

  it("offered on by a chat that then went away, it does not come back to nothing", () => {
    setVoiceMode(true, chatA);
    offerVoice(chatA);
    releaseVoice(chatA);
    vi.advanceTimersByTime(HANDOVER_MS);
    expect(voiceModeOn()).toBe(false);
  });
});

describe("a message marked as said aloud", () => {
  it("is taken once, and only while fresh", () => {
    vi.useFakeTimers();
    expect(takeSpoken()).toBe(false);
    markSpoken();
    expect(takeSpoken()).toBe(true);
    expect(takeSpoken()).toBe(false);
    markSpoken();
    vi.advanceTimersByTime(6000);
    expect(takeSpoken()).toBe(false);
    vi.useRealTimers();
  });
});

describe("what the window can do when told to", () => {
  it("does what was offered, and says when nothing offers it", () => {
    const run = vi.fn();
    expect(windowAction("newChat")).toBe(false);
    const stop = provideWindowAction("newChat", run);
    expect(windowAction("newChat")).toBe(true);
    expect(run).toHaveBeenCalledTimes(1);
    stop();
    expect(windowAction("newChat")).toBe(false);
  });
});

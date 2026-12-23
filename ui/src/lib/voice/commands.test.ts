import { describe, expect, it } from "vitest";

import { matchCommand, normalise, type Situation } from "./commands";

const quiet: Situation = {
  running: false,
  speaking: false,
  waiting: false,
  permission: false,
  options: [],
  question: false,
  call: true,
};
const at = (change: Partial<Situation>): Situation => ({ ...quiet, ...change });

describe("what was said, as the table spells it", () => {
  it("drops his name, the politeness and the punctuation", () => {
    expect(normalise("Kith, stop it please.")).toBe("stop it");
    expect(normalise("Okay, Keith — never mind!")).toBe("never mind");
    expect(normalise("Don't allow it.")).toBe("dont allow it");
    expect(normalise("  STOP  ")).toBe("stop");
  });
});

describe("a command is the whole utterance or it is a message", () => {
  it("stop stops the turn", () => {
    expect(matchCommand("Stop.", at({ running: true }))).toEqual({ kind: "stop" });
    expect(matchCommand("Kith, stop that please", at({ running: true }))).toEqual({ kind: "stop" });
  });

  it("a sentence that starts with a command word is for him", () => {
    for (const said of [
      "Stop using tabs in that file.",
      "Cancel the subscription test and rerun it",
      "Send it to the staging server when you're done",
      "Allow the retry to run three times",
      "No, use the other branch",
      "Fold the two helpers into one",
      "New chat component needs a header",
    ]) {
      expect(matchCommand(said, at({ running: true, permission: true, waiting: true }))).toBeNull();
    }
  });

  it("stop over his voice means the voice, and the turn is a second stop away", () => {
    expect(matchCommand("stop", at({ speaking: true, running: true }))).toEqual({ kind: "quiet" });
    expect(matchCommand("stop", at({ running: true }))).toEqual({ kind: "stop" });
  });

  it("stop with nothing to stop says so, rather than reaching him as a message", () => {
    expect(matchCommand("stop", quiet)).toEqual({ kind: "nothing", note: "Nothing is running." });
    expect(matchCommand("send it", quiet)?.kind).toBe("nothing");
    expect(matchCommand("scratch that", quiet)?.kind).toBe("nothing");
  });

  it("send and scratch act on what is waiting", () => {
    expect(matchCommand("Send it.", at({ waiting: true }))).toEqual({ kind: "send" });
    expect(matchCommand("Never mind.", at({ waiting: true }))).toEqual({ kind: "scratch" });
    expect(matchCommand("scratch that", at({ waiting: true }))).toEqual({ kind: "scratch" });
  });

  it("fold, and what the window does", () => {
    expect(matchCommand("Fold the conversation", quiet)).toEqual({ kind: "fold" });
    expect(matchCommand("New chat.", quiet)).toEqual({ kind: "window", action: "newChat" });
    expect(matchCommand("next tab", quiet)).toEqual({ kind: "window", action: "nextTab" });
    expect(matchCommand("Previous tab", quiet)).toEqual({ kind: "window", action: "previousTab" });
    expect(matchCommand("close this tab", quiet)).toEqual({ kind: "window", action: "closeTab" });
  });
});

describe("words that only mean something at their moment", () => {
  it("allow and deny answer a permission, and are words for him without one", () => {
    expect(matchCommand("Allow it.", at({ permission: true }))).toEqual({ kind: "allow" });
    expect(matchCommand("Approve.", at({ permission: true }))).toEqual({ kind: "allow" });
    expect(matchCommand("Don't allow it", at({ permission: true }))).toEqual({ kind: "deny" });
    expect(matchCommand("Deny.", at({ permission: true }))).toEqual({ kind: "deny" });
    expect(matchCommand("Allow it", quiet)).toBeNull();
  });

  it("a bare yes or go ahead never approves anything", () => {
    for (const said of ["Yes", "Yeah.", "Go ahead", "Okay", "Sure", "No", "Nope"]) {
      expect(matchCommand(said, at({ permission: true }))).toBeNull();
    }
  });

  it("an option is named by number, by place or by its own label", () => {
    const asked = at({ question: true, options: ["Keep both", "Use the newer one", "Ask me each time"] });
    expect(matchCommand("Option two.", asked)).toEqual({ kind: "option", index: 1 });
    expect(matchCommand("number 3", asked)).toEqual({ kind: "option", index: 2 });
    expect(matchCommand("The first one", asked)).toEqual({ kind: "option", index: 0 });
    expect(matchCommand("second", asked)).toEqual({ kind: "option", index: 1 });
    expect(matchCommand("Two", asked)).toEqual({ kind: "option", index: 1 });
    expect(matchCommand("Option to", asked)).toEqual({ kind: "option", index: 1 });
    expect(matchCommand("Keep both.", asked)).toEqual({ kind: "option", index: 0 });
  });

  it("an option that is not there, or a stray 'to', is not a choice", () => {
    const asked = at({ question: true, options: ["Keep both", "Use the newer one"] });
    expect(matchCommand("Option five", asked)).toBeNull();
    expect(matchCommand("to", asked)).toBeNull();
    expect(matchCommand("for", asked)).toBeNull();
    expect(matchCommand("Option two", quiet)).toBeNull();
  });

  it("skip leaves a question to him", () => {
    expect(matchCommand("You decide.", at({ question: true }))).toEqual({ kind: "skip" });
    expect(matchCommand("You decide.", quiet)).toBeNull();
  });

  it("queue this carries a sentence, and only while there is a turn to queue behind", () => {
    expect(matchCommand("Queue this: run the tests again.", at({ running: true }))).toEqual({
      kind: "after",
      text: "Run the tests again.",
    });
    expect(matchCommand("After this turn, commit it", at({ running: true }))).toEqual({
      kind: "after",
      text: "Commit it",
    });
    expect(matchCommand("Queue this: run the tests again.", quiet)).toBeNull();
    expect(matchCommand("queue this", at({ running: true }))).toBeNull();
  });

  it("voice mode is turned on from push to talk and off from inside it", () => {
    expect(matchCommand("Voice mode.", at({ call: false }))).toEqual({ kind: "voiceOn" });
    expect(matchCommand("Voice mode off", quiet)).toEqual({ kind: "voiceOff" });
    expect(matchCommand("Hang up", quiet)).toEqual({ kind: "voiceOff" });
    expect(matchCommand("Goodbye", at({ call: false }))).toBeNull();
    expect(matchCommand("say that again", quiet)).toEqual({ kind: "repeat" });
    expect(matchCommand("say that again", at({ call: false }))).toBeNull();
  });
});

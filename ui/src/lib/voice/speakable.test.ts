import { describe, expect, it } from "vitest";

import { finalAnswer, sentences, speakable, spokenPieces, spokenReply } from "./speakable";

describe("the part of a reply worth hearing", () => {
  it("plain prose is said as it is", () => {
    expect(speakable("Done. The build passes.")).toEqual({ text: "Done. The build passes.", more: false });
  });

  it("stops at code, and says there is more", () => {
    const reply = "Fixed it. The loop was off by one.\n\n```ts\nfor (let i = 0; i < n; i++) {}\n```\n\nThat was all.";
    expect(speakable(reply)).toEqual({ text: "Fixed it. The loop was off by one.", more: true });
    expect(spokenReply(reply)).toBe("Fixed it. The loop was off by one. The rest is on screen.");
  });

  it("a fenced block with blank lines in it is still one block", () => {
    const reply = "Here.\n\n```\na\n\nb\n```";
    expect(speakable(reply)).toEqual({ text: "Here.", more: true });
  });

  it("stops at a table", () => {
    expect(speakable("Two failed.\n\n| test | result |\n|---|---|\n| a | fail |").text).toBe("Two failed.");
  });

  it("a heading is not read, what it labels is", () => {
    expect(speakable("## Result\n\nAll green.").text).toBe("All green.");
    expect(speakable("## Result\nAll green.").text).toBe("All green.");
  });

  it("a short list is a sentence and a long one is a thing to look at", () => {
    expect(speakable("Two things changed:\n- the parser\n- its tests").text).toBe(
      "Two things changed: the parser. its tests.",
    );
    const long = "Changed:\n- a\n- b\n- c\n- d\n\nAnd more after.";
    expect(speakable(long)).toEqual({ text: "Changed:", more: true });
  });

  it("markdown's marks come off and a link is its words", () => {
    expect(speakable("It is **done** — see [the diff](https://x.test/1) and `thread.tsx`.").text).toBe(
      "It is done — see the diff and thread.tsx.",
    );
    expect(speakable("Read https://example.com/a/b for more.").text).toBe("Read a link for more.");
  });

  it("a path is its last part", () => {
    expect(speakable("I edited `ui/src/lib/voice/call.ts` only.").text).toBe("I edited call.ts only.");
  });

  it("is cut at a sentence when it runs long", () => {
    const reply = Array.from({ length: 40 }, (_one, i) => `Sentence number ${i} is here.`).join(" ");
    const { text, more } = speakable(reply, 100);
    expect(more).toBe(true);
    expect(text.length).toBeLessThanOrEqual(100);
    expect(text.endsWith(".")).toBe(true);
  });

  it("a reply that is only code is on screen, and an empty one is silence", () => {
    expect(spokenReply("```\nx\n```")).toBe("It's on screen.");
    expect(spokenReply("")).toBe("");
  });
});

describe("sentences and the pieces they are spoken in", () => {
  it("does not split inside a file name or a version", () => {
    expect(sentences("I changed thread.tsx in v0.11.0 today. It works.")).toEqual([
      "I changed thread.tsx in v0.11.0 today.",
      "It works.",
    ]);
  });

  it("the first piece is short so the first sound comes quickly", () => {
    const text = "Done. " + "This is a longer sentence that goes on for a while to fill the room. ".repeat(8);
    const pieces = spokenPieces(text.trim());
    expect(pieces.length).toBeGreaterThan(1);
    expect(pieces[0]!.length).toBeLessThanOrEqual(140);
    expect(pieces.join(" ")).toBe(text.trim());
  });
});

describe("the answer in a turn", () => {
  it("is the prose after his last tool call", () => {
    expect(
      finalAnswer([
        { type: "text", text: "Let me look." },
        { type: "tool-call" },
        { type: "reasoning", text: "hm" },
        { type: "text", text: "Now the tests." },
        { type: "tool-call" },
        { type: "text", text: "All 12 pass." },
      ]),
    ).toBe("All 12 pass.");
  });

  it("is everything he said when he called nothing, and nothing when he ended on a call", () => {
    expect(finalAnswer([{ type: "text", text: "Hello." }])).toBe("Hello.");
    expect(finalAnswer([{ type: "text", text: "Checking." }, { type: "tool-call" }])).toBe("");
  });
});

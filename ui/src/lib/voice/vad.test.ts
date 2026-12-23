import { describe, expect, it } from "vitest";

import { END_MS, Endpointer, MIN_VOICED_MS, START_MS, STEADY_MS, type Edge } from "./vad";

const FRAME = 32;
const ROOM = 0.002;
const VOICE = 0.08;

/** Speech is never level: syllables, and the gaps between them. */
const SYLLABLES = [1.1, 1.3, 0.9, 0.25, 1.2, 0.8, 0.05, 1];

/** Play `ms` of sound around `level` and collect what the endpointer said about it. A level at
 *  or above `VOICE` is played as speech — up and down; anything quieter is played flat. */
function play(endpoint: Endpointer, level: number, ms: number, flat = level < VOICE / 2): Edge[] {
  const edges: Edge[] = [];
  let frame = 0;
  for (let t = 0; t < ms; t += FRAME) {
    const now = flat ? level : level * (SYLLABLES[frame++ % SYLLABLES.length] ?? 1);
    const edge = endpoint.feed(now, FRAME);
    if (edge) edges.push(edge);
  }
  return edges;
}

describe("where an utterance starts and ends", () => {
  it("a sentence is a start, then an end once the pause has run", () => {
    const endpoint = new Endpointer();
    expect(play(endpoint, ROOM, 1000)).toEqual([]);
    expect(play(endpoint, VOICE, 1500)).toEqual(["start"]);
    expect(endpoint.isSpeaking()).toBe(true);
    expect(play(endpoint, ROOM, END_MS - FRAME * 2)).toEqual([]);
    expect(play(endpoint, ROOM, FRAME * 3)).toEqual(["end"]);
    expect(endpoint.isSpeaking()).toBe(false);
  });

  it("a click shorter than the start time is nothing at all", () => {
    const endpoint = new Endpointer();
    play(endpoint, ROOM, 500);
    expect(play(endpoint, VOICE, START_MS - FRAME)).toEqual([]);
    expect(play(endpoint, ROOM, 2000)).toEqual([]);
  });

  it("a cough is discarded, not sent", () => {
    const endpoint = new Endpointer();
    play(endpoint, ROOM, 500);
    expect(play(endpoint, VOICE, MIN_VOICED_MS - FRAME * 2)).toEqual(["start"]);
    expect(play(endpoint, ROOM, END_MS + FRAME)).toEqual(["discard"]);
  });

  it("a pause shorter than the limit keeps the sentence in one piece", () => {
    const endpoint = new Endpointer();
    play(endpoint, ROOM, 500);
    const edges = [
      ...play(endpoint, VOICE, 800),
      ...play(endpoint, ROOM, END_MS - 200),
      ...play(endpoint, VOICE, 800),
      ...play(endpoint, ROOM, END_MS + FRAME),
    ];
    expect(edges).toEqual(["start", "end"]);
  });

  it("the pause is as long as it was set to be", () => {
    const endpoint = new Endpointer({ endMs: 300 });
    play(endpoint, ROOM, 500);
    play(endpoint, VOICE, 600);
    expect(play(endpoint, ROOM, 320)).toEqual(["end"]);
    endpoint.setEndMs(1500);
    play(endpoint, VOICE, 600);
    expect(play(endpoint, ROOM, 1400)).toEqual([]);
  });

  it("someone who never pauses is cut at the limit and sent as it stands", () => {
    const endpoint = new Endpointer({ maxMs: 3000 });
    play(endpoint, ROOM, 500);
    expect(play(endpoint, VOICE, 3200)).toEqual(["start", "end", "start"]);
  });

  it("a fan switching on is taken for speech once, dropped, and is the room from then on", () => {
    const endpoint = new Endpointer();
    play(endpoint, ROOM, 500);
    const fan = 0.02;
    // Nothing can tell in the first tenth of a second; a second and a half of one level can.
    expect(play(endpoint, fan, STEADY_MS + 200)).toEqual(["start", "discard"]);
    // Left running it starts nothing more…
    expect(play(endpoint, fan, 20_000)).toEqual([]);
    // …a voice over it still does, and ends when the voice does.
    expect(play(endpoint, VOICE, 700)).toEqual(["start"]);
    expect(play(endpoint, fan, END_MS + FRAME)).toEqual(["end"]);
  });

  it("a noise louder than any floor is dropped each time and never sent", () => {
    const endpoint = new Endpointer();
    play(endpoint, ROOM, 500);
    const edges = play(endpoint, 0.3, 10_000, true);
    expect(edges.length).toBeGreaterThan(0);
    expect(edges.filter((edge) => edge === "end")).toEqual([]);
  });

  it("quiet speech in a silent room is still speech", () => {
    const endpoint = new Endpointer();
    play(endpoint, 0.0005, 1000);
    expect(play(endpoint, 0.02, 600, false)).toEqual(["start"]);
  });

  it("reset forgets the sentence under way", () => {
    const endpoint = new Endpointer();
    play(endpoint, ROOM, 500);
    play(endpoint, VOICE, 600);
    endpoint.reset();
    expect(endpoint.isSpeaking()).toBe(false);
    expect(play(endpoint, ROOM, END_MS + 500)).toEqual([]);
  });
});

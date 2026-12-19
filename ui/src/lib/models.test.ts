import { describe, expect, it } from "vitest";

import {
  AS_LISTED,
  isNew,
  narrow,
  narrowedBy,
  NO_NARROWING,
  ORDERS,
  otherNamesIn,
  rank,
  scoresOf,
  value,
  vendorOf,
  vendorsIn,
  type Narrowing,
} from "./models";
import type { ModelOption } from "./backend";

/** A catalogue entry with everything unknown, so each test states only what it is about. */
function model(over: Partial<ModelOption> = {}): ModelOption {
  return {
    id: "vendor/model",
    name: "Vendor: model",
    promptPerMTok: null,
    completionPerMTok: null,
    cacheReadPerMTok: null,
    cacheWritePerMTok: null,
    context: null,
    supportsTools: true,
    intelligenceIndex: null,
    codingIndex: null,
    scores: {},
    turnCost: null,
    aliasOf: "",
    arena: null,
    description: "",
    knowledgeCutoff: "",
    releasedOn: null,
    maxOutput: null,
    webSearchPerCall: null,
    openWeights: false,
    retiresOn: null,
    inputModalities: ["text"],
    supportsImages: false,
    supportsFiles: false,
    supportsReasoning: false,
    ...over,
  };
}

/** The real shape, from OpenRouter's catalogue on the day this was written. */
const FABLE = model({
  id: "anthropic/claude-fable-5.2",
  name: "Anthropic: Claude Fable 5.2",
  promptPerMTok: 8,
  completionPerMTok: 40,
  turnCost: 32.04,
  intelligenceIndex: 65,
  codingIndex: 58,
  context: 1_000_000,
  releasedOn: "2026-06-09",
});
const NEON = model({
  id: "google/gemini-4-neon",
  name: "Google: Gemini 4 Neon",
  promptPerMTok: 3,
  completionPerMTok: 15,
  turnCost: 12.03,
  intelligenceIndex: 62,
  codingIndex: 59,
  context: 2_000_000,
  releasedOn: "2026-10-02",
});
const NANO = model({
  id: "mistralai/mistral-5-nano",
  name: "Mistral: Mistral 5 Nano",
  promptPerMTok: 0.05,
  completionPerMTok: 0.11,
  turnCost: 0.097,
  intelligenceIndex: 36,
  context: 262_144,
  openWeights: true,
  releasedOn: "2026-12-17",
});

const by = (key: string) => ORDERS.find((one) => one.key === key)!;
const ids = (models: ModelOption[]) => models.map((one) => one.id);
const only = (over: Partial<Narrowing>): Narrowing => ({ ...NO_NARROWING, ...over });
const NOW = Date.parse("2026-12-18");

describe("value", () => {
  it("is intelligence per dollar of a turn", () => {
    expect(value(FABLE)).toBeCloseTo(65 / 32.04);
    // Nano scores a little over half as much and costs three hundred times less.
    expect(value(NANO)! / value(FABLE)!).toBeGreaterThan(100);
  });

  it("is unknown for a model nobody measured or nobody priced, rather than zero", () => {
    expect(value(model({ turnCost: 1 }))).toBeNull();
    expect(value(model({ intelligenceIndex: 50 }))).toBeNull();
  });
});

describe("rank", () => {
  it("orders each column on its own number — that is the whole point of clicking one", () => {
    const ranked = (key: string) => ids(rank([NANO, FABLE, NEON], by(key)))[0];
    expect(ranked("intelligence")).toBe(FABLE.id);
    expect(ranked("coding")).toBe(NEON.id);
    expect(ranked("value")).toBe(NANO.id);
    expect(ranked("price")).toBe(NANO.id); // cheapest first, unasked
    expect(ranked("context")).toBe(NEON.id);
    expect(ranked("released")).toBe(NANO.id); // newest first, unasked
  });

  it("turns over when the same column is clicked again", () => {
    expect(ids(rank([NANO, FABLE, NEON], by("intelligence"), true))).toEqual([
      NANO.id,
      NEON.id,
      FABLE.id,
    ]);
    expect(ids(rank([NANO, FABLE], by("price"), true))[0]).toBe(FABLE.id);
  });

  it("puts what nobody measured last, whichever way the column is turned", () => {
    // The trap in every one of these: an unscored model leading the list reads as a
    // recommendation the catalogue never made — and "lowest first" is where it hides.
    const unknown = model({ id: "unknown" });
    const weak = model({ id: "weak", intelligenceIndex: 1 });
    expect(ids(rank([unknown, weak], by("intelligence")))).toEqual(["weak", "unknown"]);
    expect(ids(rank([unknown, weak], by("intelligence"), true))).toEqual(["weak", "unknown"]);
    expect(ids(rank([unknown, NANO], by("price")))).toEqual([NANO.id, "unknown"]);
  });

  it("counts free as the lowest price, not as an unknown one", () => {
    const free = model({ id: "free", promptPerMTok: 0, completionPerMTok: 0 });
    expect(ids(rank([NANO, model({ id: "unpriced" }), free], by("price")))).toEqual([
      "free",
      NANO.id,
      "unpriced",
    ]);
  });

  it("keeps the provider's order within a tie, so the list does not reshuffle", () => {
    const a = model({ id: "a", intelligenceIndex: 50 });
    const b = model({ id: "b", intelligenceIndex: 50 });
    expect(ids(rank([a, b], by("intelligence")))).toEqual(["a", "b"]);
    expect(ids(rank([b, a], by("intelligence")))).toEqual(["b", "a"]);
  });

  it("leaves an unmeasured catalogue exactly as the provider listed it", () => {
    expect(ids(rank([NANO, FABLE, NEON], AS_LISTED))).toEqual([NANO.id, FABLE.id, NEON.id]);
  });

  it("never drops a model, whatever it is missing", () => {
    const pool = [FABLE, NEON, model({ id: "bare" })];
    for (const order of ORDERS) {
      expect(rank(pool, order)).toHaveLength(3);
      expect(rank(pool, order, true)).toHaveLength(3);
    }
  });
});

describe("vendors", () => {
  it("reads the maker off the id, alias or not", () => {
    expect(vendorOf(FABLE)).toBe("anthropic");
    expect(vendorOf(model({ id: "~anthropic/claude-fable-latest" }))).toBe("anthropic");
    expect(vendorOf(model({ id: "llama3:8b" }))).toBe("");
  });

  it("lists them by how much they offer, spelled the way the catalogue spells them", () => {
    const second = model({ id: "google/gemini-4-carbon", name: "Google: Gemini 4 Carbon" });
    expect(vendorsIn([FABLE, NEON, second])).toEqual([
      { key: "Google", label: "Google", count: 2 },
      { key: "Anthropic", label: "Anthropic", count: 1 },
    ]);
  });

  it("counts one company once, however many prefixes it publishes under", () => {
    // `meta` and `meta-llama` both call themselves Meta. Listed twice, each with half
    // the models, the filter would be asking you to know that history.
    const muse = model({ id: "meta/muse-ember-1.1", name: "Meta: Muse Ember 1.1" });
    const llama = model({ id: "meta-llama/llama-4", name: "Meta: Llama 4" });
    const bare = model({ id: "nameless/thing", name: "thing" });
    expect(vendorsIn([muse, llama, bare])).toEqual([
      { key: "Meta", label: "Meta", count: 2 },
      { key: "nameless", label: "nameless", count: 1 },
    ]);
    const meta = narrow([muse, llama, bare, FABLE], only({ vendors: new Set(["Meta"]) }), NOW);
    expect(ids(meta)).toEqual([muse.id, llama.id]);
  });
});

describe("narrow", () => {
  const pool = [FABLE, NEON, NANO];

  it("keeps everything when nothing is asked", () => {
    expect(narrow(pool, NO_NARROWING, NOW)).toHaveLength(3);
    expect(narrowedBy(NO_NARROWING)).toBe(0);
  });

  it("finds words in the name or the id", () => {
    expect(ids(narrow(pool, only({ query: "  GEMINI " }), NOW))).toEqual([NEON.id]);
    expect(ids(narrow(pool, only({ query: "mistralai/" }), NOW))).toEqual([NANO.id]);
  });

  it("treats two makers as either, and everything else as both", () => {
    const either = only({ vendors: new Set(["Anthropic", "Google"]) });
    expect(ids(narrow(pool, either, NOW))).toEqual([FABLE.id, NEON.id]);
    // …and a second kind of condition narrows that again.
    expect(ids(narrow(pool, { ...either, context: "1m", price: "5" }, NOW))).toEqual([NEON.id]);
    expect(narrowedBy({ ...either, context: "1m", price: "5" })).toBe(4);
  });

  it("draws the context line at or above, not above", () => {
    expect(ids(narrow(pool, only({ context: "1m" }), NOW))).toEqual([FABLE.id, NEON.id]);
    expect(ids(narrow(pool, only({ context: "200k" }), NOW))).toHaveLength(3);
  });

  it("never mistakes an unknown price for a low one", () => {
    const unpriced = model({ id: "unpriced" });
    const free = model({ id: "free", promptPerMTok: 0, completionPerMTok: 0 });
    const freeIn = model({ id: "free-in", promptPerMTok: 0, completionPerMTok: 2 });
    const all = [...pool, unpriced, free, freeIn];
    expect(ids(narrow(all, only({ price: "0.5" }), NOW))).toEqual([NANO.id, "free", "free-in"]);
    // Free means the whole thing is, not just the half that gets quoted.
    expect(ids(narrow(all, only({ price: "free" }), NOW))).toEqual(["free"]);
  });

  it("counts age from today, and leaves out what has no date", () => {
    const undated = model({ id: "undated" });
    expect(ids(narrow([...pool, undated], only({ age: "30" }), NOW))).toEqual([NANO.id]);
    expect(ids(narrow([...pool, undated], only({ age: "90" }), NOW))).toEqual([NEON.id, NANO.id]);
  });

  it("sets a floor under the score, where the first step only asks that there is one", () => {
    const unscored = model({ id: "unscored" });
    const all = [...pool, unscored];
    expect(ids(narrow(all, only({ score: "scored" }), NOW))).toHaveLength(3);
    expect(ids(narrow(all, only({ score: "60" }), NOW))).toEqual([FABLE.id, NEON.id]);
  });

  it("does not take silence about tools for a yes", () => {
    const silent = model({ id: "silent", supportsTools: null });
    expect(ids(narrow([silent, NANO], only({ must: new Set(["tools", "open"]) }), NOW))).toEqual([
      NANO.id,
    ]);
  });
});

describe("otherNamesIn", () => {
  const alias = model({ id: "~anthropic/claude-fable-latest", aliasOf: FABLE.id });
  const tee = model({ id: `${NANO.id}:tee` });
  const onlyFree = model({ id: "recursive/flint:free" });
  const local = model({ id: "llama3:8b" });
  const all = [alias, FABLE, NANO, tee, onlyFree, local];

  it("is the aliases and the twins of a model already listed", () => {
    expect([...otherNamesIn(all)].sort()).toEqual([alias.id, tee.id].sort());
  });

  it("leaves alone a model that only exists under a suffix, and every local tag", () => {
    // `:free` with no paid original is not a duplicate of anything, and `llama3:8b` is
    // simply how that model is spelled.
    expect(ids(narrow(all, only({ baseOnly: true }), NOW))).toEqual([
      FABLE.id,
      NANO.id,
      onlyFree.id,
      local.id,
    ]);
  });
});

describe("isNew", () => {
  it("is the last three weeks, and nothing dated in the future", () => {
    expect(isNew(NANO, NOW)).toBe(true);
    expect(isNew(NEON, NOW)).toBe(false);
    expect(isNew(model({ releasedOn: "2027-01-01" }), NOW)).toBe(false);
    expect(isNew(model(), NOW)).toBe(false);
  });
});

describe("scoresOf", () => {
  it("shows every published index, the headline ones first, under readable names", () => {
    const scored = model({ scores: { legal: 42, coding_agent: 58, intelligence: 65, cyber: 30 } });
    expect(scoresOf(scored).map((one) => one.label)).toEqual([
      "Intelligence",
      "Coding agent",
      "Cyber",
      "Legal",
    ]);
  });
});

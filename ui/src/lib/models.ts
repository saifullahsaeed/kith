/**
 * Finding a model in a catalogue of four hundred, so nobody has to go and read about
 * them somewhere else.
 *
 * Two different acts, kept apart because they behave differently:
 *
 *  - an **order** answers "best by which measure". There is only ever one, it is the
 *    column you clicked, and clicking it again turns it over.
 *  - a **narrowing** answers "must be like this". They combine — every one you add is
 *    another condition — which is how "a cheap Google model from this quarter that takes
 *    images" stops being a question you answer by reading 384 rows.
 *
 * Every number here comes from the provider — Artificial Analysis' indices and Design
 * Arena's head-to-head ranks, both carried in OpenRouter's catalogue — except `value`,
 * which is one division on two of them and is defined in full below. None of it is a
 * judgement of ours dressed as data.
 */

import type { ModelOption } from "@/lib/backend";

/**
 * What a million tokens of work costs, for the mix Kith runs.
 *
 * Not the input price, which is the number everyone quotes and the least true: a turn
 * bills output at four to five times input, and every request is cached, so most of a
 * warm round's prompt is billed at the read rate. The server works it out (cached input
 * and output blended 1:4) because its recommendations rank on the same figure, and two
 * copies of that arithmetic would one day disagree.
 */
export function turnCost(model: ModelOption): number | null {
  return model.turnCost;
}

/** Intelligence per dollar of that turn — "is it worth what it costs", as a number. */
export function value(model: ModelOption): number | null {
  if (model.turnCost === null || model.intelligenceIndex === null) return null;
  return model.intelligenceIndex / model.turnCost;
}

/* ── Orders ───────────────────────────────────────────────────────────── */

/** One way to order the catalogue, and the column that shows the number it ordered on. */
export interface Order {
  key: string;
  /** The column heading. */
  label: string;
  /** What the order is *for*, in a line — shown under the table for the active one. */
  hint: string;
  /** Which end comes first on the first click: ability and recency read best high-first,
   *  price reads best low-first. */
  first: "high" | "low";
  /** The number being ordered on. Null sorts last whichever way the column is turned —
   *  a model nobody measured must not outrank one that was measured and did badly, and
   *  must not lead a "lowest first" list either. */
  score: (model: ModelOption) => number | null;
  /** That number as the cell shows it. */
  of: (model: ModelOption) => string;
  /** Needs published scores. Hidden on a catalogue that has none, where it would be a
   *  column of dashes. */
  measured?: boolean;
}

const points = (score: number | null) => (score === null ? "—" : score.toFixed(0));

export const ORDERS: Order[] = [
  {
    key: "intelligence",
    label: "Intel",
    hint: "Artificial Analysis' intelligence index — general ability across reasoning, knowledge and code. The widest-measured score there is.",
    first: "high",
    score: (m) => m.intelligenceIndex,
    of: (m) => points(m.intelligenceIndex),
    measured: true,
  },
  {
    key: "coding",
    label: "Code",
    hint: "The coding-agent index: how well it sees a programming job through with tools, which is most of what Kith does. Measured for far fewer models.",
    first: "high",
    score: (m) => m.codingIndex,
    of: (m) => points(m.codingIndex),
    measured: true,
  },
  {
    key: "value",
    label: "Value",
    hint: "Intelligence points per dollar of work. Left alone this favours whatever is nearly free — set a minimum score beside it and it becomes “the cheapest model that is good enough”.",
    first: "high",
    score: value,
    of: (m) => {
      const worth = value(m);
      return worth === null ? "—" : worth < 10 ? worth.toFixed(1) : Math.round(worth).toString();
    },
    measured: true,
  },
  {
    key: "context",
    label: "Context",
    hint: "How much he can hold at once. Past a point this stops mattering; below it nothing else does.",
    first: "high",
    score: (m) => m.context,
    of: (m) => formatTokens(m.context),
  },
  {
    key: "price",
    label: "In / out",
    hint: "By what a million tokens of work costs — cached input and output blended 1:4 — rather than by the input price, which flatters the dearest models.",
    first: "low",
    // Unpriced is unknown, not cheapest. Free is a real price and does come first.
    score: (m) =>
      m.turnCost ?? (m.promptPerMTok === 0 && m.completionPerMTok === 0 ? 0 : null),
    of: () => "",
  },
  {
    key: "released",
    label: "Released",
    hint: "Release date. The honest answer to “what should I try today” when everything else is a tie.",
    first: "high",
    score: (m) => released(m),
    of: (m) => (m.releasedOn ? m.releasedOn.slice(0, 7) : "—"),
  },
];

/** The catalogue as the provider listed it — what there is to go on when nothing is measured. */
export const AS_LISTED: Order = {
  key: "listed",
  label: "",
  hint: "",
  first: "high",
  score: () => null,
  of: () => "",
};

function released(model: ModelOption): number | null {
  if (!model.releasedOn) return null;
  const at = Date.parse(model.releasedOn);
  return Number.isNaN(at) ? null : at;
}

function formatTokens(tokens: number | null): string {
  if (!tokens) return "—";
  if (tokens >= 1_000_000) return `${(tokens / 1_000_000).toFixed(1).replace(/\.0$/, "")}M`;
  return `${Math.round(tokens / 1000)}K`;
}

/**
 * Order the catalogue, unmeasured models last.
 *
 * `turned` flips the order's natural direction — but never moves the unknowns, which
 * stay at the bottom either way. Stable within a tie on the provider's own order, so the
 * list does not reshuffle under you between renders.
 */
export function rank(models: ModelOption[], by: Order, turned = false): ModelOption[] {
  const highFirst = (by.first === "high") !== turned;
  return models
    .map((model, index) => ({ model, index, score: by.score(model) }))
    .sort((a, b) => {
      if (a.score === null && b.score === null) return a.index - b.index;
      if (a.score === null) return 1;
      if (b.score === null) return -1;
      return (highFirst ? b.score - a.score : a.score - b.score) || a.index - b.index;
    })
    .map((entry) => entry.model);
}

/* ── Who made it ──────────────────────────────────────────────────────── */

/** `~anthropic/claude-fable-latest` → `anthropic`. Empty where an id has no maker in it,
 *  which is every local model. */
export function vendorOf(model: ModelOption): string {
  const id = model.id.replace(/^~/, "");
  const slash = id.indexOf("/");
  return slash === -1 ? "" : id.slice(0, slash);
}

/**
 * Each id prefix, under the maker's own name for itself.
 *
 * Names arrive as "Anthropic: Claude Fable 5.2", and "Anthropic" reads better in a menu
 * than the slug. It is also the only thing that says two prefixes are one company:
 * `meta` and `meta-llama` both call themselves "Meta", and a filter that lists Meta
 * twice — each with half its models — is asking you to know that history. A prefix whose
 * models never name a maker keeps its slug.
 */
function makers(models: ModelOption[]): Map<string, string> {
  const names = new Map<string, string>();
  for (const model of models) {
    const slug = vendorOf(model);
    if (!slug || names.has(slug)) continue;
    const colon = model.name.indexOf(": ");
    if (colon > 0) names.set(slug, model.name.slice(0, colon));
  }
  return names;
}

export interface Vendor {
  /** The maker's name, which is also what a narrowing holds. */
  key: string;
  label: string;
  count: number;
}

/** Everyone with a model in this catalogue, most models first. */
export function vendorsIn(models: ModelOption[]): Vendor[] {
  const names = makers(models);
  const found = new Map<string, Vendor>();
  for (const model of models) {
    const slug = vendorOf(model);
    if (!slug) continue;
    const label = names.get(slug) ?? slug;
    const seen = found.get(label);
    if (seen) seen.count += 1;
    else found.set(label, { key: label, label, count: 1 });
  }
  return [...found.values()].sort((a, b) => b.count - a.count || a.label.localeCompare(b.label));
}

/* ── Narrowing ────────────────────────────────────────────────────────── */

/** A choice of one from a short ladder — context, price, age. */
export interface Step<T> {
  key: string;
  label: string;
  at: T;
}

/** Context windows worth drawing a line at, in tokens. */
export const CONTEXT_STEPS: Step<number>[] = [
  { key: "any", label: "Any context", at: 0 },
  { key: "128k", label: "128K+ context", at: 128_000 },
  { key: "200k", label: "200K+ context", at: 200_000 },
  { key: "400k", label: "400K+ context", at: 400_000 },
  { key: "1m", label: "1M+ context", at: 1_000_000 },
];

/** Price ceilings, in dollars per million *input* tokens. Input because a turn re-sends
 *  its whole history every round, so that is the price a long session is made of — and
 *  because it is the number people already carry in their heads. */
export const PRICE_STEPS: Step<number | null>[] = [
  { key: "any", label: "Any price", at: null },
  { key: "free", label: "Free", at: 0 },
  { key: "0.5", label: "Under $0.50 in", at: 0.5 },
  { key: "2", label: "Under $2 in", at: 2 },
  { key: "5", label: "Under $5 in", at: 5 },
];

/** How recently it came out, in days. */
export const AGE_STEPS: Step<number>[] = [
  { key: "any", label: "Any age", at: 0 },
  { key: "30", label: "Last 30 days", at: 30 },
  { key: "90", label: "Last 3 months", at: 90 },
  { key: "180", label: "Last 6 months", at: 180 },
  { key: "365", label: "Last year", at: 365 },
];

/** A floor on the intelligence index. The first step past "any" asks only that there
 *  *is* a score: most of a catalogue has none, and an unscored model can only be judged
 *  by trying it. Paired with the value order this is how you ask for the cheapest model
 *  that is good enough, with your own idea of enough. */
export const SCORE_STEPS: Step<number | null>[] = [
  { key: "any", label: "Any score", at: null },
  { key: "scored", label: "Has a score", at: 0 },
  { key: "30", label: "Intel 30+", at: 30 },
  { key: "40", label: "Intel 40+", at: 40 },
  { key: "50", label: "Intel 50+", at: 50 },
  { key: "60", label: "Intel 60+", at: 60 },
];

/** A yes-or-no requirement. They chain: each one on is another thing the model must be. */
export interface Requirement {
  key: string;
  label: string;
  /** What it means, and why you would want it. Shown on hover. */
  hint: string;
  matches: (model: ModelOption) => boolean;
}

/* `null` means the provider did not say, and an unknown is never treated as a yes: a
 * requirement for tool support must not hand back a model that merely failed to mention it. */
export const REQUIREMENTS: Requirement[] = [
  {
    key: "tools",
    label: "Tools",
    hint: "Calls tools. Kith is a loop around tool calls, so a model without this cannot do the job at all — unknown does not count as yes.",
    matches: (m) => m.supportsTools === true,
  },
  {
    key: "images",
    label: "Images",
    hint: "Takes pictures as input — screenshots, diagrams, a photo of a whiteboard.",
    matches: (m) => m.supportsImages,
  },
  {
    key: "files",
    label: "Files",
    hint: "Takes files directly, rather than needing their text pasted in.",
    matches: (m) => m.supportsFiles,
  },
  {
    key: "reasoning",
    label: "Reasoning",
    hint: "Has a thinking budget an effort setting can actually move. On anything else the Thinking control means nothing.",
    matches: (m) => m.supportsReasoning,
  },
  {
    key: "open",
    label: "Open weights",
    hint: "The weights are published, so the model can outlive whoever is serving it today.",
    matches: (m) => m.openWeights,
  },
  {
    key: "cached",
    label: "Quotes caching",
    hint: "Publishes a cached-read price. Kith caches every request, so on a warm round most of the prompt bills at that rate — usually a tenth of input.",
    matches: (m) => m.cacheReadPerMTok !== null,
  },
  {
    key: "staying",
    label: "Not retiring",
    hint: "No withdrawal date announced. A model with one will stop answering on a day already in the calendar.",
    matches: (m) => !m.retiresOn,
  },
];

/** Everything the list is narrowed by, as one value — so it can be counted, cleared and tested. */
export interface Narrowing {
  /** Words to find in the name or the id. */
  query: string;
  /** Makers to keep, by the name `vendorsIn` lists them under. Empty keeps everyone. */
  vendors: ReadonlySet<string>;
  /** Keys into the four ladders. */
  context: string;
  price: string;
  age: string;
  score: string;
  /** Keys into `REQUIREMENTS`. */
  must: ReadonlySet<string>;
  /** Hide other names for a model already in the list — see `otherNamesIn`. */
  baseOnly: boolean;
}

export const NO_NARROWING: Narrowing = {
  query: "",
  vendors: new Set(),
  context: "any",
  price: "any",
  age: "any",
  score: "any",
  must: new Set(),
  baseOnly: false,
};

/** How many conditions are on, not counting the search words — for "clear 3 filters". */
export function narrowedBy(by: Narrowing): number {
  return (
    by.vendors.size +
    by.must.size +
    (by.context !== "any" ? 1 : 0) +
    (by.price !== "any" ? 1 : 0) +
    (by.age !== "any" ? 1 : 0) +
    (by.score !== "any" ? 1 : 0)
  );
}

/**
 * The ids that are only another name for a model already listed.
 *
 * Two kinds. An alias (`~vendor/x-latest`) points at a real model and wears its scores.
 * A twin (`vendor/x:free`, `vendor/x:tee`) is the same weights served differently, and
 * counts only when `vendor/x` is itself in the catalogue — a model that exists *only* as
 * `:free` is not a duplicate of anything, and a local tag like `llama3:8b` is simply how
 * that model is spelled. Both sit beside the original on every score, so a leaderboard
 * that shows them is the same model two or three times before the next one starts.
 */
export function otherNamesIn(models: ModelOption[]): Set<string> {
  const ids = new Set(models.map((model) => model.id));
  const out = new Set<string>();
  for (const model of models) {
    const colon = model.id.lastIndexOf(":");
    if (model.aliasOf || (colon > 0 && ids.has(model.id.slice(0, colon)))) out.add(model.id);
  }
  return out;
}

const DAY = 86_400_000;

/** Everything that passes every condition. AND throughout, except among makers, where
 *  ticking two means either. */
export function narrow(
  models: ModelOption[],
  by: Narrowing,
  now: number = Date.now(),
): ModelOption[] {
  const needle = by.query.trim().toLowerCase();
  const minContext = CONTEXT_STEPS.find((step) => step.key === by.context)?.at ?? 0;
  const ceiling = PRICE_STEPS.find((step) => step.key === by.price)?.at ?? null;
  const days = AGE_STEPS.find((step) => step.key === by.age)?.at ?? 0;
  const floor = SCORE_STEPS.find((step) => step.key === by.score)?.at ?? null;
  const required = REQUIREMENTS.filter((one) => by.must.has(one.key));
  const others = by.baseOnly ? otherNamesIn(models) : null;
  const names = by.vendors.size > 0 ? makers(models) : null;

  return models.filter((model) => {
    if (others?.has(model.id)) return false;
    if (
      needle &&
      !model.id.toLowerCase().includes(needle) &&
      !model.name.toLowerCase().includes(needle)
    ) {
      return false;
    }
    if (names) {
      const slug = vendorOf(model);
      if (!by.vendors.has(names.get(slug) ?? slug)) return false;
    }
    if (minContext > 0 && (model.context ?? 0) < minContext) return false;
    if (ceiling !== null) {
      // An unknown price is not a low one. "Free" means both sides are, not just input.
      if (model.promptPerMTok === null) return false;
      if (ceiling === 0) {
        if (model.promptPerMTok !== 0 || model.completionPerMTok !== 0) return false;
      } else if (model.promptPerMTok >= ceiling) return false;
    }
    if (days > 0) {
      const at = released(model);
      if (at === null || now - at > days * DAY) return false;
    }
    if (floor !== null && (model.intelligenceIndex === null || model.intelligenceIndex < floor)) {
      return false;
    }
    return required.every((one) => one.matches(model));
  });
}

/** Out in the last three weeks — new enough that you may not have heard of it. */
export function isNew(model: ModelOption, now: number = Date.now()): boolean {
  const at = released(model);
  return at !== null && now - at <= 21 * DAY && now >= at;
}

/** What a model can be given and what it can do, as short words for a row. */
export function capabilitiesOf(model: ModelOption): string[] {
  const out: string[] = [];
  if (model.supportsTools === true) out.push("tools");
  if (model.supportsImages) out.push("images");
  if (model.supportsFiles) out.push("files");
  if (model.supportsReasoning) out.push("reasoning");
  if (model.openWeights) out.push("open");
  return out;
}

/** Every published score as a label and a number, the headline ones first.
 *  `coding_agent` → "Coding agent": the provider's own name for it, made readable. */
export function scoresOf(model: ModelOption): { key: string; label: string; score: number }[] {
  const lead = ["intelligence", "coding_agent", "engineering"];
  return Object.entries(model.scores)
    .map(([key, score]) => ({
      key,
      label: (key.charAt(0).toUpperCase() + key.slice(1)).replaceAll("_", " "),
      score,
    }))
    .sort((a, b) => {
      const [ia, ib] = [lead.indexOf(a.key), lead.indexOf(b.key)];
      if (ia !== -1 || ib !== -1) return (ia === -1 ? 99 : ia) - (ib === -1 ? 99 : ib);
      return a.label.localeCompare(b.label);
    });
}

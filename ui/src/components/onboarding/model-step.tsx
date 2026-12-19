import { useEffect, useMemo, useRef, useState } from "react";
import {
  ArrowDown,
  ArrowUp,
  Check,
  ChevronDown,
  PackageOpen,
  Scale,
  Search,
  Sparkles,
  Trophy,
  Wallet,
  X,
} from "lucide-react";

import { Dropdown } from "@/components/ui/dropdown";
import {
  formatContext,
  formatPrice,
  type ModelOption,
  type Pick as ModelPick,
  type Tier,
} from "@/lib/backend";
import {
  AGE_STEPS,
  AS_LISTED,
  capabilitiesOf,
  CONTEXT_STEPS,
  isNew,
  narrow,
  narrowedBy,
  NO_NARROWING,
  ORDERS,
  otherNamesIn,
  PRICE_STEPS,
  rank,
  REQUIREMENTS,
  SCORE_STEPS,
  scoresOf,
  turnCost,
  value,
  vendorsIn,
  type Narrowing,
  type Order,
  type Vendor,
} from "@/lib/models";
import { cn } from "@/lib/utils";

/** A catalogue can run to hundreds of entries. Rendering them all costs a visible frame
 *  drop on the first keystroke — so a page at a time, and a button for the next one,
 *  rather than a wall that says "narrow the search" to someone who came to browse. */
const PAGE = 40;

const TIER_ICONS: Record<Tier, typeof Sparkles> = {
  frontier: Sparkles,
  value: Scale,
  budget: Wallet,
  open: PackageOpen,
};

/** Column widths, shared by the heading and every row so the two cannot drift apart.
 *  Narrower containers drop the columns that matter least first — the onboarding card is
 *  a third the width of the settings page and shows the same table. */
const COLUMNS: Record<string, string> = {
  intelligence: "w-10",
  coding: "hidden w-10 @2xl:block",
  value: "hidden w-12 @3xl:block",
  context: "hidden w-14 @xl:block",
  price: "w-32",
  released: "hidden w-16 @3xl:block",
};

/**
 * Choosing a model out of a list that might be three long or four hundred.
 *
 * Three layers, each answering a different question, in the order someone asks them.
 *
 * **The cards** answer "just tell me". They are not a price ladder: each is a different
 * reason to pick a model — the most capable, the best per dollar near the top, the best
 * per dollar when the bill matters more, the strongest with published weights — and each
 * carries the numbers it was chosen on, so the recommendation can be checked rather than
 * taken on faith.
 *
 * **The bar** answers "show me the ones like this": words, who made it, how much it
 * holds, what it costs, how new it is, how well it scored, and what it must be able to
 * do. They all combine.
 *
 * **The table** answers "which of those is best", by whichever column you click, and each
 * row opens to everything else the provider says about the model — which is the part
 * that means nobody has to go and read a model page somewhere else to decide.
 *
 * Where a provider publishes no scores at all the score columns and the score filter are
 * simply absent; price, context and age still sort and filter, because those it does say.
 */
export function ModelStep({
  models,
  suggested,
  selected,
  current = "",
  flow = false,
  onSelect,
}: {
  models: ModelOption[];
  suggested: ModelPick[];
  selected: string;
  /** The model in use right now, where there is one — marked in the list so "what am I
   *  on" does not have to be remembered while reading four hundred rows. */
  current?: string;
  /** Let the list run down the page instead of scrolling inside a box of its own. Right
   *  where the page is the scroller, as in Settings — a scrolling list inside a scrolling
   *  page is two wheels fighting over one finger. The wizard keeps the box: its buttons
   *  live under the list and must stay reachable. */
  flow?: boolean;
  onSelect: (id: string) => void;
}) {
  // Only where the provider publishes measurements. On a plain OpenAI-compatible
  // endpoint there is nothing to rank by, and columns of dashes are worse than none.
  const measured = useMemo(() => models.some((one) => one.intelligenceIndex !== null), [models]);
  const others = useMemo(() => otherNamesIn(models), [models]);
  const vendors = useMemo(() => vendorsIn(models), [models]);

  /* Other names start hidden: on a ranked list an alias and its `:tee` twin sit beside the
   * original on every score, so the top ten is four models shown two or three times. One
   * click brings them back, and a search that finds only hidden ones says so. */
  const [by, setBy] = useState<Narrowing>(() => ({ ...NO_NARROWING, baseOnly: true }));
  const [orderKey, setOrderKey] = useState("");
  const [turned, setTurned] = useState(false);
  const [opened, setOpened] = useState("");
  const [shown, setShown] = useState(PAGE);

  const columns = useMemo(() => ORDERS.filter((one) => measured || !one.measured), [measured]);
  const order: Order =
    columns.find((one) => one.key === orderKey) ?? (measured ? columns[0] : AS_LISTED);

  /** Any change to what is listed goes back to the first page of it. */
  const change = (next: Partial<Narrowing>) => {
    setBy((was) => ({ ...was, ...next }));
    setShown(PAGE);
  };
  const sortBy = (key: string) => {
    if (key === order.key) setTurned((was) => !was);
    else {
      setOrderKey(key);
      setTurned(false);
    }
    setShown(PAGE);
  };
  const toggleMust = (key: string) => {
    const next = new Set(by.must);
    if (!next.delete(key)) next.add(key);
    change({ must: next });
  };

  const picks = useMemo(
    () =>
      suggested
        .map((pick) => ({ pick, model: models.find((entry) => entry.id === pick.modelId) }))
        .filter((entry): entry is { pick: ModelPick; model: ModelOption } => Boolean(entry.model)),
    [suggested, models],
  );

  const listed = useMemo(() => {
    const kept = narrow(models, by);
    // What the same words and conditions would find among the hidden names — so an empty
    // list can say "three under another name" instead of "nothing".
    const hidden = by.baseOnly ? narrow(models, { ...by, baseOnly: false }).length - kept.length : 0;
    return { rows: rank(kept, order, turned), hidden };
  }, [models, by, order, turned]);

  const active = narrowedBy(by);
  const rows = listed.rows.slice(0, shown);
  const left = listed.rows.length - rows.length;
  const highFirst = (order.first === "high") !== turned;

  return (
    <div className="@container space-y-4">
      {picks.length > 0 ? (
        <div className="grid grid-cols-1 gap-2 @lg:grid-cols-2 @5xl:grid-cols-4">
          {picks.map(({ pick, model }) => (
            <PickCard
              key={pick.modelId}
              pick={pick}
              model={model}
              active={pick.modelId === selected}
              onSelect={() => onSelect(pick.modelId)}
            />
          ))}
        </div>
      ) : null}

      <div>
        <div className="flex flex-wrap items-center gap-2">
          <div className="relative min-w-52 flex-1">
            <Search className="text-muted-foreground pointer-events-none absolute top-1/2 left-3 size-4 -translate-y-1/2" />
            <input
              className="focus-visible:border-ring focus-visible:ring-ring/40 w-full rounded-md border bg-transparent py-1.5 pr-8 pl-9 text-sm shadow-xs outline-none transition-colors focus-visible:ring-2"
              placeholder={`Search all ${models.length} models…`}
              value={by.query}
              spellCheck={false}
              onChange={(event) => change({ query: event.target.value })}
            />
            {by.query ? (
              <button
                type="button"
                aria-label="Clear the search"
                onClick={() => change({ query: "" })}
                className="text-muted-foreground hover:text-foreground absolute top-1/2 right-2 -translate-y-1/2 p-1"
              >
                <X className="size-3.5" />
              </button>
            ) : null}
          </div>

          {vendors.length > 1 ? (
            <VendorMenu
              vendors={vendors}
              chosen={by.vendors}
              onChange={(next) => change({ vendors: next })}
            />
          ) : null}
          <Ladder
            label="Context window"
            steps={CONTEXT_STEPS}
            value={by.context}
            onChange={(context) => change({ context })}
          />
          <Ladder
            label="Price"
            steps={PRICE_STEPS}
            value={by.price}
            onChange={(price) => change({ price })}
          />
          <Ladder
            label="Released"
            steps={AGE_STEPS}
            value={by.age}
            onChange={(age) => change({ age })}
          />
          {measured ? (
            <Ladder
              label="Intelligence score"
              steps={SCORE_STEPS}
              value={by.score}
              onChange={(score) => change({ score })}
            />
          ) : null}
        </div>

        {/* Requirements, which chain. A separate row and a separate shape from the column
            headings on purpose: one of those is a choice between axes and only one can be
            true, these are conditions and any number can. */}
        <div className="mt-2.5 flex flex-wrap items-center gap-1">
          <span className="text-muted-foreground/60 me-1 text-ui-xs">Must have</span>
          {REQUIREMENTS.map((one) => (
            <Chip
              key={one.key}
              on={by.must.has(one.key)}
              title={one.hint}
              onClick={() => toggleMust(one.key)}
            >
              {one.label}
            </Chip>
          ))}
          {others.size > 0 ? (
            // One unit, so a narrow row wraps the rule with its chip, not away from it.
            <span className="flex items-center">
              <span className="bg-border mx-1.5 h-3.5 w-px" />
              <Chip
                on={!by.baseOnly}
                title="Also list other names for a model already here: the “-latest” aliases, and the :free and :tee twins. They score the same as the original, so they are left out of a ranking unless you ask."
                onClick={() => change({ baseOnly: !by.baseOnly })}
              >
                Aliases and twins
              </Chip>
            </span>
          ) : null}
        </div>

        <div className="text-muted-foreground mt-3 flex items-baseline gap-2 text-ui-xs">
          <span>
            <span className="text-foreground font-medium tabular-nums">{listed.rows.length}</span>
            {listed.rows.length === models.length ? " models" : ` of ${models.length} models`}
            {order.key !== AS_LISTED.key ? (
              <span className="text-muted-foreground/70">
                {" · "}
                {orderWords(order, highFirst)}
              </span>
            ) : null}
            {/* Said every time, not only when the list comes up empty: "Free" with the
                twins hidden leaves out most of what is free, and a count that quietly
                falls short of the total with nothing to clear reads as a bug. */}
            {listed.hidden > 0 ? (
              <>
                <span className="text-muted-foreground/70"> · </span>
                <button
                  type="button"
                  onClick={() => change({ baseOnly: false })}
                  title="The “-latest” aliases and the :free and :tee twins of a model already listed. They score the same as the original, so a ranking leaves them out unless you ask."
                  className="hover:text-foreground underline decoration-dotted underline-offset-2"
                >
                  {listed.hidden} more under another name
                </button>
              </>
            ) : null}
          </span>
          <span className="flex-1" />
          {active > 0 || by.query ? (
            <button
              type="button"
              onClick={() => change({ ...NO_NARROWING, baseOnly: by.baseOnly })}
              className="hover:text-foreground underline underline-offset-2"
            >
              {active > 0 ? `Clear ${active === 1 ? "the filter" : `${active} filters`}` : "Clear"}
            </button>
          ) : null}
        </div>

        {/* `clip`, not `hidden`: both round the corners, but `hidden` makes this box a
            scroll container, and then the heading sticks to it instead of to the page. */}
        <div className="mt-1.5 overflow-clip rounded-md border">
          <div className={flow ? undefined : "max-h-[32rem] overflow-y-auto"}>
            {/* Stuck to the top of whatever is scrolling: forty rows down, which column is
                which is exactly the thing you have forgotten. */}
            <div className="text-muted-foreground/60 bg-muted sticky top-0 z-10 flex items-center gap-3 border-b px-3 py-1.5 text-ui-2xs font-medium tracking-wide uppercase">
              <span className="w-6 shrink-0" />
              <span className="min-w-0 flex-1">Model</span>
              {columns.map((column) => (
                <button
                  key={column.key}
                  type="button"
                  title={column.hint}
                  aria-sort={
                    column.key !== order.key ? "none" : highFirst ? "descending" : "ascending"
                  }
                  onClick={() => sortBy(column.key)}
                  className={cn(
                    "hover:text-foreground shrink-0 tracking-wide uppercase transition-colors",
                    COLUMNS[column.key],
                    column.key === order.key && "text-kith",
                  )}
                >
                  <span className="flex items-center justify-end gap-0.5">
                    {column.label}
                    {column.key !== order.key ? null : highFirst ? (
                      <ArrowDown className="size-3 shrink-0" />
                    ) : (
                      <ArrowUp className="size-3 shrink-0" />
                    )}
                  </span>
                </button>
              ))}
              <span className="w-4 shrink-0" />
            </div>

            {rows.length === 0 ? (
              <div className="text-muted-foreground space-y-1 p-6 text-center text-sm">
                <p>
                  {by.query && active > 0
                    ? `Nothing matching “${by.query}” fits those filters.`
                    : by.query
                      ? `Nothing matches “${by.query}”.`
                      : "No model fits all of that."}
                </p>
                {listed.hidden > 0 ? (
                  <button
                    type="button"
                    onClick={() => change({ baseOnly: false })}
                    className="text-kith text-ui-xs underline underline-offset-2"
                  >
                    {listed.hidden === 1
                      ? "One does under another name — show it"
                      : `${listed.hidden} do under another name — show them`}
                  </button>
                ) : null}
              </div>
            ) : (
              rows.map((option, index) => (
                <Row
                  key={option.id}
                  option={option}
                  place={index + 1}
                  columns={columns}
                  active={option.id === selected}
                  current={option.id === current}
                  open={opened === option.id}
                  onToggle={() => setOpened((was) => (was === option.id ? "" : option.id))}
                  onSelect={() => onSelect(option.id)}
                />
              ))
            )}
            {left > 0 ? (
              <button
                type="button"
                onClick={() => setShown((was) => was + PAGE)}
                className="text-muted-foreground hover:text-foreground hover:bg-accent/60 w-full border-t px-3 py-2 text-center text-xs transition-colors"
              >
                Show {Math.min(PAGE, left)} more
                <span className="text-muted-foreground/60"> · {left} left</span>
              </button>
            ) : null}
          </div>
        </div>
        <p className="text-muted-foreground/70 mt-2 text-ui-xs leading-relaxed">
          {order.hint ? `${order.hint} ` : ""}
          {measured
            ? "Scores are Artificial Analysis and Design Arena, carried in OpenRouter's catalogue. "
            : ""}
          Prices are per million tokens, from the provider.
        </p>
      </div>
    </div>
  );
}

/** "by intelligence, highest first" — the order in words, beside the count. */
function orderWords(order: Order, highFirst: boolean): string {
  const names: Record<string, [string, string, string]> = {
    intelligence: ["by intelligence", "highest first", "lowest first"],
    coding: ["by coding score", "highest first", "lowest first"],
    value: ["by intelligence per dollar", "best first", "worst first"],
    context: ["by context window", "largest first", "smallest first"],
    price: ["by cost of a turn", "dearest first", "cheapest first"],
    released: ["by release date", "newest first", "oldest first"],
  };
  const [what, high, low] = names[order.key] ?? [order.label, "", ""];
  return `${what}, ${highFirst ? high : low}`;
}

function Chip({
  on,
  title,
  onClick,
  children,
}: {
  on: boolean;
  title: string;
  onClick: () => void;
  children: React.ReactNode;
}) {
  return (
    <button
      type="button"
      title={title}
      aria-pressed={on}
      onClick={onClick}
      className={cn(
        "rounded-md border px-2 py-1 text-ui-xs transition-colors",
        on
          ? "border-kith/40 bg-kith-soft text-kith font-medium"
          : "text-muted-foreground hover:text-foreground hover:bg-accent/60 border-transparent",
      )}
    >
      {children}
    </button>
  );
}

/** One of the pick-one filters. The first step is always "any", and anything else lights
 *  the control up — four dropdowns in a row otherwise give no sign of which are doing
 *  something. */
function Ladder({
  label,
  steps,
  value: chosen,
  onChange,
}: {
  label: string;
  steps: { key: string; label: string }[];
  value: string;
  onChange: (key: string) => void;
}) {
  return (
    <Dropdown
      ariaLabel={label}
      value={chosen}
      options={steps.map((step) => ({ value: step.key, label: step.label }))}
      onChange={onChange}
      align="end"
      className={cn(
        "w-[9.25rem] shrink-0 [&>button]:py-1.5",
        chosen !== steps[0].key &&
          "[&>button]:border-kith/50 [&>button]:bg-kith-soft [&>button]:text-kith [&>button]:font-medium",
      )}
    />
  );
}

/**
 * Who made it — tick as many as you like.
 *
 * Its own menu rather than the shared dropdown because that one picks a single thing and
 * closes, and "Anthropic or Google" is the commonest question asked of this filter. Forty
 * makers is also past what a menu can be scanned for, so it searches.
 */
function VendorMenu({
  vendors,
  chosen,
  onChange,
}: {
  vendors: Vendor[];
  chosen: ReadonlySet<string>;
  onChange: (next: Set<string>) => void;
}) {
  const [open, setOpen] = useState(false);
  const [find, setFind] = useState("");
  const ref = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!open) return;
    const onDoc = (event: MouseEvent) => {
      if (ref.current && !ref.current.contains(event.target as Node)) setOpen(false);
    };
    const onKey = (event: KeyboardEvent) => event.key === "Escape" && setOpen(false);
    document.addEventListener("mousedown", onDoc);
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("mousedown", onDoc);
      document.removeEventListener("keydown", onKey);
    };
  }, [open]);

  const needle = find.trim().toLowerCase();
  const offered = needle
    ? vendors.filter((one) => one.label.toLowerCase().includes(needle))
    : vendors;
  const label =
    chosen.size === 0
      ? "All labs"
      : chosen.size === 1
        ? (vendors.find((one) => chosen.has(one.key))?.label ?? "1 lab")
        : `${chosen.size} labs`;

  const toggle = (key: string) => {
    const next = new Set(chosen);
    if (!next.delete(key)) next.add(key);
    onChange(next);
  };

  return (
    <div ref={ref} className="relative w-[9.25rem] shrink-0">
      <button
        type="button"
        aria-label="Who made it"
        aria-haspopup="listbox"
        aria-expanded={open}
        onClick={() => setOpen((was) => !was)}
        className={cn(
          "hover:border-ring focus-visible:border-ring flex w-full items-center justify-between gap-1 rounded-md border bg-transparent px-2 py-1.5 text-sm outline-none transition-colors",
          chosen.size > 0 && "border-kith/50 bg-kith-soft text-kith font-medium",
        )}
      >
        <span className="truncate">{label}</span>
        <ChevronDown
          className={cn("size-3 shrink-0 opacity-60 transition-transform", open && "rotate-180")}
        />
      </button>
      {open ? (
        <div className="bg-popover absolute right-0 z-50 mt-1 w-64 rounded-lg border p-1 shadow-xl">
          {vendors.length > 8 ? (
            <input
              autoFocus
              value={find}
              spellCheck={false}
              placeholder="Find a lab…"
              onChange={(event) => setFind(event.target.value)}
              className="placeholder:text-muted-foreground/60 mb-1 w-full border-b bg-transparent px-2 py-1.5 text-sm outline-none"
            />
          ) : null}
          <div role="listbox" aria-multiselectable className="max-h-72 overflow-auto">
            {offered.length === 0 ? (
              <p className="text-muted-foreground px-2 py-3 text-center text-xs">
                No lab by that name.
              </p>
            ) : (
              offered.map((one) => {
                const on = chosen.has(one.key);
                return (
                  <button
                    key={one.key}
                    type="button"
                    role="option"
                    aria-selected={on}
                    onClick={() => toggle(one.key)}
                    className="hover:bg-accent flex w-full items-center gap-2 rounded-md px-2 py-1.5 text-left text-sm"
                  >
                    <span
                      className={cn(
                        "flex size-3.5 shrink-0 items-center justify-center rounded-[3px] border",
                        on && "border-kith bg-kith text-background",
                      )}
                    >
                      {on ? <Check className="size-3" strokeWidth={3} /> : null}
                    </span>
                    <span className="min-w-0 flex-1 truncate">{one.label}</span>
                    <span className="text-muted-foreground/60 font-mono text-ui-xs tabular-nums">
                      {one.count}
                    </span>
                  </button>
                );
              })
            )}
          </div>
          {chosen.size > 0 ? (
            <button
              type="button"
              onClick={() => onChange(new Set())}
              className="text-muted-foreground hover:text-foreground mt-1 w-full border-t px-2 pt-1.5 pb-1 text-left text-xs"
            >
              All labs
            </button>
          ) : null}
        </div>
      ) : null}
    </div>
  );
}

function PickCard({
  pick,
  model,
  active,
  onSelect,
}: {
  pick: ModelPick;
  model: ModelOption;
  active: boolean;
  onSelect: () => void;
}) {
  const Icon = TIER_ICONS[pick.tier] ?? Sparkles;
  return (
    <button
      type="button"
      onClick={onSelect}
      className={`hover:border-kith/50 flex flex-col rounded-xl border p-3 text-left transition-all duration-150 hover:bg-card ${
        active ? "border-kith bg-kith-soft/40 ring-ring/40 ring-2" : "bg-card/60"
      }`}
    >
      <span className="flex items-center gap-2">
        <Icon className={`size-4 shrink-0 ${active ? "text-kith" : "text-muted-foreground"}`} />
        <span className="text-sm font-semibold">{pick.headline}</span>
        {active ? <Check className="text-kith ml-auto size-4 shrink-0" /> : null}
      </span>

      <span className="mt-2 truncate text-xs font-medium" title={model.id}>
        {shortName(model.id)}
      </span>
      <Prices model={model} />

      <span className="mt-2 flex flex-wrap gap-1">
        {model.intelligenceIndex !== null ? (
          <Badge title="Artificial Analysis intelligence index — general ability">
            intel {model.intelligenceIndex.toFixed(0)}
          </Badge>
        ) : null}
        {model.codingIndex !== null ? (
          <Badge title="Artificial Analysis coding-agent index — seeing a programming job through with tools">
            code {model.codingIndex.toFixed(0)}
          </Badge>
        ) : null}
        <Badge>{formatContext(model.context)} ctx</Badge>
        {model.openWeights ? <Badge>open weights</Badge> : null}
      </span>

      <span className="text-muted-foreground/85 mt-2 flex-1 text-ui-xs leading-relaxed">
        {pick.reason}
      </span>
    </button>
  );
}

/**
 * What a model costs, all four numbers.
 *
 * Input alone was the headline for a while and it is not the price of anything: a turn
 * bills output at four to five times input, and Kith caches every request, so most of a
 * warm round's prompt is billed at the read rate instead of the input rate. On
 * claude-opus-5 those are $5 in, $25 out, $0.50 cache read, $6.25 cache write — quoting
 * the $5 makes the dearest model in the list look like the cheapest thing on the card.
 *
 * Cache prices are omitted rather than zeroed when a provider does not quote them, which
 * is the honest reading: several cache automatically and charge nothing for it, and a
 * "$0.00" there would be a claim nobody made.
 */
export function Prices({ model }: { model: ModelOption }) {
  return (
    <span className="text-muted-foreground mt-0.5 flex flex-wrap font-mono text-ui-xs leading-relaxed">
      <span className="whitespace-nowrap">
        {formatPrice(model.promptPerMTok)}
        <span className="text-muted-foreground/60"> in</span>
      </span>
      <span className="text-muted-foreground/40 px-1">·</span>
      <span className="whitespace-nowrap">
        {formatPrice(model.completionPerMTok)}
        <span className="text-muted-foreground/60"> out</span>
      </span>
      {model.cacheReadPerMTok !== null ? (
        <>
          <span className="text-muted-foreground/40 px-1">·</span>
          <span className="whitespace-nowrap" title="What a cached prompt token costs to read back">
            {formatPrice(model.cacheReadPerMTok)}
            <span className="text-muted-foreground/60"> cached</span>
          </span>
        </>
      ) : null}
      {model.cacheWritePerMTok !== null ? (
        <>
          <span className="text-muted-foreground/40 px-1">·</span>
          <span className="whitespace-nowrap" title="What it costs to put a prompt into the cache">
            {formatPrice(model.cacheWritePerMTok)}
            <span className="text-muted-foreground/60"> to cache</span>
          </span>
        </>
      ) : null}
    </span>
  );
}

/** The full price on hover, for the list rows where only in/out fit. */
function priceTitle(option: ModelOption): string {
  const parts = [
    `${formatPrice(option.promptPerMTok)} in`,
    `${formatPrice(option.completionPerMTok)} out`,
  ];
  if (option.cacheReadPerMTok !== null) {
    parts.push(`${formatPrice(option.cacheReadPerMTok)} cached read`);
  }
  if (option.cacheWritePerMTok !== null) {
    parts.push(`${formatPrice(option.cacheWritePerMTok)} cache write`);
  }
  return `${parts.join(" · ")} — per million tokens`;
}

function Badge({ children, title }: { children: React.ReactNode; title?: string }) {
  return (
    <span
      title={title}
      className="bg-muted text-muted-foreground rounded px-1.5 py-0.5 font-mono text-ui-2xs"
    >
      {children}
    </span>
  );
}

function Row({
  option,
  place,
  columns,
  active,
  current,
  open,
  onToggle,
  onSelect,
}: {
  option: ModelOption;
  /** Its position in the list as it is filtered and ordered now. */
  place: number;
  columns: Order[];
  active: boolean;
  current: boolean;
  open: boolean;
  onToggle: () => void;
  onSelect: () => void;
}) {
  return (
    <div className={cn("border-b last:border-b-0", active && "bg-kith-soft/50")}>
      <div className="hover:bg-accent/60 flex items-center gap-3 px-3 text-sm transition-colors">
        {/* Two targets in one row: everything but the chevron picks the model, the chevron
            opens it. Reading about a model and choosing it are not the same click. */}
        <button
          type="button"
          onClick={onSelect}
          aria-pressed={active}
          className="flex min-w-0 flex-1 items-center gap-3 py-2 text-left"
        >
          <span className="text-muted-foreground/40 w-6 shrink-0 text-right font-mono text-ui-xs tabular-nums">
            {active ? <Check className="text-kith ms-auto size-3.5" /> : place}
          </span>
          <span className="min-w-0 flex-1">
            <span className="flex items-center gap-1.5">
              <span className="truncate" title={option.id}>
                {option.name || option.id}
              </span>
              {current ? <Tag tone="kith">in use</Tag> : null}
              {isNew(option) ? <Tag tone="new">new</Tag> : null}
            </span>
            <span className="text-muted-foreground/50 flex items-center gap-1.5 text-ui-2xs">
              <span className="truncate font-mono">{option.id}</span>
              {option.aliasOf ? (
                <span
                  className="shrink-0"
                  title={`Another name for ${option.aliasOf}, which is where its scores come from. It follows whatever is newest, so what answers can change without you choosing it.`}
                >
                  → {shortName(option.aliasOf)}
                </span>
              ) : null}
              {/* What it can be given and what it can do, on the row rather than one model at
                  a time behind the chevron: comparing two on it should not mean opening both. */}
              {option.supportsTools === false ? (
                <span
                  className="text-destructive shrink-0"
                  title="Cannot call tools — Kith is a loop around tool calls, so this model cannot do the job"
                >
                  no tools
                </span>
              ) : null}
              {capabilitiesOf(option)
                .filter((can) => can !== "tools")
                .map((can) => (
                  <span
                    key={can}
                    className="border-border/50 text-muted-foreground/60 hidden shrink-0 rounded border px-1 leading-[1.3] @lg:inline"
                    title={CAN_MEANS[can]}
                  >
                    {can}
                  </span>
                ))}
              {option.context ? (
                <span className="shrink-0 tabular-nums @xl:hidden" title="Context window">
                  {formatContext(option.context)} ctx
                </span>
              ) : null}
              {option.retiresOn ? (
                <span
                  className="shrink-0 text-orange-400"
                  title="The provider intends to withdraw it on this date"
                >
                  retires {option.retiresOn}
                </span>
              ) : null}
            </span>
          </span>

          {columns.map((column) =>
            column.key === "price" ? (
              <span
                key={column.key}
                className={cn(
                  "text-muted-foreground shrink-0 text-right font-mono text-xs whitespace-nowrap",
                  COLUMNS.price,
                )}
                title={priceTitle(option)}
              >
                {formatPrice(option.promptPerMTok)}
                <span className="text-muted-foreground/50"> / </span>
                {formatPrice(option.completionPerMTok)}
              </span>
            ) : (
              <span
                key={column.key}
                className={cn(
                  "shrink-0 text-right font-mono text-xs tabular-nums",
                  COLUMNS[column.key],
                  column.score(option) === null
                    ? "text-muted-foreground/30"
                    : "text-muted-foreground",
                )}
              >
                {column.of(option)}
              </span>
            ),
          )}
        </button>
        <button
          type="button"
          onClick={onToggle}
          aria-label={open ? "Hide the details" : "Show the details"}
          aria-expanded={open}
          className="text-muted-foreground/40 hover:text-foreground -me-1 w-4 shrink-0 py-1 transition-colors"
        >
          <ChevronDown className={cn("size-3.5 transition-transform", open && "rotate-180")} />
        </button>
      </div>

      {open ? <Detail option={option} active={active} onSelect={onSelect} /> : null}
    </div>
  );
}

function Tag({ tone, children }: { tone: "kith" | "new"; children: React.ReactNode }) {
  return (
    <span
      className={cn(
        "shrink-0 rounded px-1 text-ui-2xs leading-[1.5] font-medium",
        tone === "kith" ? "bg-kith-soft text-kith" : "bg-emerald-500/15 text-emerald-500",
      )}
    >
      {children}
    </span>
  );
}

/** Everything else the provider says about it — the reason this panel can answer a
 *  question without a browser. */
function Detail({
  option,
  active,
  onSelect,
}: {
  option: ModelOption;
  active: boolean;
  onSelect: () => void;
}) {
  const cost = turnCost(option);
  const worth = value(option);
  const scores = scoresOf(option);
  const facts: [string, string][] = [
    ["Context", formatContext(option.context)],
    ["Max reply", option.maxOutput ? formatContext(option.maxOutput) : "—"],
    ["Knows up to", option.knowledgeCutoff || "—"],
    ["Released", option.releasedOn ?? "—"],
    // The blended figure the value column is built on, shown wherever that column could
    // have sent someone — a score you cannot see the arithmetic of is a claim.
    ["A turn costs", cost === null ? "—" : `${formatPrice(cost)}/Mtok`],
    ["Intel per $", worth === null ? "—" : worth < 10 ? worth.toFixed(1) : worth.toFixed(0)],
  ];

  return (
    <div className="bg-muted/25 space-y-2.5 border-t px-3 py-2.5 ps-12">
      {option.description ? (
        <p className="text-muted-foreground max-w-[90ch] text-ui-xs leading-relaxed">
          {option.description}
        </p>
      ) : null}

      <dl className="grid max-w-3xl grid-cols-2 gap-x-6 gap-y-1 @2xl:grid-cols-3">
        {facts.map(([label, fact]) => (
          <div key={label} className="flex items-baseline justify-between gap-2">
            <dt className="text-muted-foreground/60 text-ui-2xs">{label}</dt>
            <dd className="font-mono text-ui-xs tabular-nums">{fact}</dd>
          </div>
        ))}
      </dl>

      {scores.length > 0 ? (
        <div className="flex flex-wrap items-center gap-1">
          {scores.map((one) => (
            <Badge key={one.key} title={`Artificial Analysis ${one.label.toLowerCase()} index`}>
              <span className="text-muted-foreground/70 font-sans">{one.label} </span>
              {one.score.toFixed(0)}
            </Badge>
          ))}
          {option.aliasOf ? (
            <span className="text-muted-foreground/60 text-ui-2xs">
              measured on {option.aliasOf}
            </span>
          ) : null}
        </div>
      ) : null}

      {option.arena ? (
        <p className="text-muted-foreground flex items-center gap-1.5 text-ui-xs">
          <Trophy className="size-3 shrink-0 text-orange-400" />
          Design Arena: ranked #{option.arena.rank} at {option.arena.category}
          {option.arena.winRate !== null
            ? ` — wins ${option.arena.winRate.toFixed(0)}% of them`
            : ""}
        </p>
      ) : null}

      <div className="flex flex-wrap items-center gap-1">
        <Prices model={option} />
        {option.webSearchPerCall ? (
          <Badge title="Charged per search, on top of tokens">
            {formatPrice(option.webSearchPerCall)}/search
          </Badge>
        ) : null}
        {option.supportsReasoning ? <Badge>reasoning</Badge> : null}
        {option.supportsImages ? <Badge>images</Badge> : null}
        {option.supportsFiles ? <Badge>files</Badge> : null}
      </div>

      <button
        type="button"
        onClick={onSelect}
        disabled={active}
        className={cn(
          "rounded-md border px-2 py-1 text-ui-xs transition-colors",
          active
            ? "border-kith/40 text-kith cursor-default"
            : "hover:border-kith/50 hover:bg-card text-muted-foreground hover:text-foreground",
        )}
      >
        {active ? "Chosen" : "Use this model"}
      </button>
    </div>
  );
}

/** "google/gemini-3.5-flash-lite" → "gemini-3.5-flash-lite": the vendor prefix is
 *  the least useful part when the cards sit side by side. */
function shortName(id: string): string {
  const slash = id.indexOf("/");
  return slash === -1 ? id : id.slice(slash + 1);
}

/** What each capability word means, for the hover. The words are short so a row stays scannable;
 *  the sentence is here so short does not mean cryptic. */
const CAN_MEANS: Record<string, string> = {
  images: "Takes pictures as input — a screenshot, a diagram, a photo",
  files: "Takes files directly, rather than needing their text pasted in",
  reasoning: "Has a thinking budget the effort control can actually move",
  open: "Weights are published, so it can outlive whoever serves it today",
};

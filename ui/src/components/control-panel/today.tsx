/**
 * Today: what needs you, what he is doing, and what changed — the panel's first screen.
 *
 * It replaced "Overview", which was seven count tiles and the last fourteen timeline lines. The
 * tiles answered "how much is in there", which nobody opens the panel to ask. Nothing on it said
 * that he had stopped a session at its budget — the thing you would want to know first.
 *
 * So the screen is a few questions, in the order you would ask them, drawn from the snapshot and
 * the timeline the panel already holds (no request of its own):
 *
 *   1. Needs you — a session he stopped at its budget.
 *   2. Coming up — reminders about to fire, and the standing jobs.
 *   3. What changed — today's events.
 *
 * It also had plans waiting for your OK and the board tasks he was working. Both went with the
 * project board: what a conversation is working through is its own task list, in that chat.
 */
import { useMemo, useState, type ReactNode } from "react";
import { useNavigate } from "react-router";
import { Bell, Brain, CirclePause, MessageCircleQuestion, Repeat } from "lucide-react";

import type { BrainSnapshot, Message, TimelineEvent } from "@/lib/backend/brain";
import { time } from "@/lib/dates";
import { pathForSettings } from "@/lib/router";
import { cn } from "@/lib/utils";
import { BUTTON, Card, CardHead, Empty, KindTile, Label, PageTitle, Segmented } from "./chrome";
import { matches } from "./format";
import type { Tab } from "./types";

type Window = "today" | "week";
type Lens = "all" | "work" | "mind";

const DAY = 86_400_000;

/** Local midnight, `days` ago. */
function since(days: number): number {
  const now = new Date();
  return new Date(now.getFullYear(), now.getMonth(), now.getDate()).getTime() - days * DAY;
}

const at = (iso: string) => {
  const ms = new Date(iso).getTime();
  return Number.isNaN(ms) ? 0 : ms;
};

/** One line of plain text from his markdown: no emphasis marks, no code ticks, no headings. */
function plain(text: string): string {
  return text
    .replace(/```[\s\S]*?```/g, " ")
    .replace(/[*_`#>]+/g, "")
    .replace(/\[([^\]]+)\]\([^)]+\)/g, "$1")
    .replace(/\s+/g, " ")
    .trim();
}

/** The first sentence, or the first `max` characters, whichever is shorter. */
function firstSentence(text: string, max = 140): string {
  const flat = plain(text);
  const end = flat.search(/[.!?](\s|$)/);
  const cut = end > 20 && end < max ? flat.slice(0, end + 1) : flat.slice(0, max);
  return cut.length < flat.length && !/[.!?]$/.test(cut) ? `${cut.trimEnd()}…` : cut;
}

export function Today({
  snap,
  timeline,
  query,
  onNavigate,
  create,
}: {
  snap: BrainSnapshot;
  timeline: TimelineEvent[];
  query: string;
  onNavigate: (tab: Tab) => void;
  create: (kind: string, data: Record<string, unknown>) => Promise<void>;
}) {
  const [window, setWindow] = useState<Window>("today");
  const from = since(window === "today" ? 0 : 6);
  const date = new Date().toLocaleDateString(undefined, { weekday: "long", day: "numeric", month: "long" });

  return (
    <div className="flex flex-col gap-[22px]">
      <PageTitle
        title="Today"
        subtitle={`${date} — what's waiting on you, what's coming up, and what changed ${window === "today" ? "since this morning" : "this week"}.`}
      >
        <Segmented
          label="How far back"
          value={window}
          onChange={setWindow}
          options={[
            { value: "today", label: "Today" },
            { value: "week", label: "This week" },
          ]}
        />
      </PageTitle>

      {/* Two columns that each stack at their own height. They used to be two fixed-height rows
          (402px and 440px) so the cards lined up across — which, on the quiet days that are most
          days, meant two tall framed boxes holding one empty-state line each. The columns still
          share their edges; only the empty space went. */}
      <div className="grid grid-cols-[2.2fr_1fr] items-start gap-4">
        <div className="flex min-w-0 flex-col gap-4">
          <NeedsYou snap={snap} from={from} onNavigate={onNavigate} />
          <WhatChanged
            snap={snap}
            timeline={timeline}
            from={from}
            query={query}
            onNavigate={onNavigate}
            onWiden={window === "today" ? () => setWindow("week") : undefined}
          />
        </div>
        <div className="flex min-w-0 flex-col gap-4">
          <ComingUp snap={snap} onNavigate={onNavigate} create={create} />
          <MindToday snap={snap} from={from} onNavigate={onNavigate} />
        </div>
      </div>
    </div>
  );
}

/* ── Needs you ──────────────────────────────────────────────────────────── */

function NeedsYou({
  snap,
  from,
  onNavigate,
}: {
  snap: BrainSnapshot;
  from: number;
  onNavigate: (tab: Tab) => void;
}) {
  const navigate = useNavigate();

  /* A session he stopped at its budget is the one alert that leaves work unfinished until you
     act. Only today's: the alerts log keeps them forever, and last week's stop is not news. */
  const stopped: Message[] = useMemo(
    () =>
      snap.messages
        .filter((m) => m.kind === "stuck" && at(m.created_at) >= Math.max(from, since(0)))
        .sort((a, b) => at(b.created_at) - at(a.created_at))
        .slice(0, 1),
    [snap.messages, from],
  );

  return (
    /* Amber only when something is in it: colour means state here, and an amber card saying
       "nothing" is an alarm about nothing. */
    <Card tone={stopped.length ? "attention" : "neutral"} label="Needs you">
      <CardHead
        tone={stopped.length ? "attention" : "neutral"}
        dot={stopped.length ? "attention" : undefined}
        count={stopped.length}
      >
        Needs you
      </CardHead>

      {stopped.map((message) => (
        <div key={message.id} className="border-border bg-card mx-3 mt-3 mb-1 flex items-start gap-3 rounded-[10px] border p-3">
          <KindTile tone="attention">
            <CirclePause />
          </KindTile>
          <div className="flex min-w-0 flex-1 flex-col gap-[3px]">
            <div className="flex items-baseline gap-2">
              <span className="text-ui font-semibold">He stopped a session at its budget</span>
              <span className="text-muted-foreground/80 text-ui-xs">{time(message.created_at)}</span>
            </div>
            <span className="text-foreground/80 line-clamp-2 text-ui leading-[1.45]">{firstSentence(message.body, 200)}</span>
            <div className="mt-2 flex gap-2">
              <button
                type="button"
                className={cn(BUTTON.primary, BUTTON.small)}
                onClick={() => (message.link ? navigate(message.link) : onNavigate("projects"))}
              >
                Carry on
              </button>
              <button type="button" className={cn(BUTTON.secondary, BUTTON.small)} onClick={() => navigate(pathForSettings("budget"))}>
                Raise the budget
              </button>
            </div>
          </div>
        </div>
      ))}
      {stopped.length === 0 ? (
        <div className="p-4">
          <Empty title="Nothing is waiting on you">
            A session he stops at its budget shows up here until you carry on or raise it.
          </Empty>
        </div>
      ) : null}
    </Card>
  );
}

/* ── Coming up ──────────────────────────────────────────────────────────── */

/** Minutes from now until a wall-clock time today (or tomorrow, once it has passed). */
function minutesUntil(hour: number, minute = 0, dayOffset = 0): number {
  const now = new Date();
  const then = new Date(now.getFullYear(), now.getMonth(), now.getDate() + dayOffset, hour, minute);
  if (then.getTime() <= now.getTime()) then.setDate(then.getDate() + 1);
  return Math.max(1, Math.round((then.getTime() - now.getTime()) / 60_000));
}

function ComingUp({
  snap,
  onNavigate,
  create,
}: {
  snap: BrainSnapshot;
  onNavigate: (tab: Tab) => void;
  create: (kind: string, data: Record<string, unknown>) => Promise<void>;
}) {
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const pending = snap.reminders
    .filter((r) => r.status === "pending")
    .sort((a, b) => at(a.fire_at) - at(b.fire_at));
  const fired = snap.reminders.length - pending.length;
  const standing = snap.schedules.filter((s) => s.status === "active");

  /* The three times people actually pick. The old composer took minutes only — "in 30 min" —
     which made "tomorrow at nine" an arithmetic problem. */
  const choices = [
    { label: "In 30 min", minutes: () => 30 },
    { label: "Tonight", minutes: () => minutesUntil(21) },
    { label: "Tomorrow 9:00", minutes: () => minutesUntil(9, 0, 1) },
  ];
  const remind = async (minutes: number) => {
    const text = note.trim();
    if (!text || busy) return;
    setBusy(true);
    try {
      await create("reminder", { note: text, in_minutes: minutes });
      setNote("");
    } finally {
      setBusy(false);
    }
  };

  return (
    <Card label="Coming up">
      <CardHead
        action={
          <button type="button" onClick={() => onNavigate("reminders")} className="text-foreground/80 hover:text-foreground text-xs">
            Reminders
          </button>
        }
      >
        Coming up
      </CardHead>
      <div className="flex min-h-0 flex-1 flex-col gap-3.5 p-4">
        {pending.length === 0 ? (
          <Empty title="Nothing is due">
            No reminders are waiting to fire.{fired ? ` The last ${fired} have all fired.` : ""}
          </Empty>
        ) : (
          <div className="flex flex-col gap-1">
            {pending.slice(0, 3).map((reminder) => (
              <div key={reminder.id} className="bg-muted/50 flex flex-col gap-0.5 rounded-[10px] px-3 py-2">
                <span className="line-clamp-2 text-ui">{plain(reminder.note)}</span>
                <span className="text-kith text-ui-sm">{reminder.fires}</span>
              </div>
            ))}
          </div>
        )}
        <form
          className="flex flex-col gap-2"
          onSubmit={(event) => {
            event.preventDefault();
            void remind(30);
          }}
        >
          <label htmlFor="today-remind" className="text-muted-foreground/80 text-ui-xs font-semibold tracking-[0.1em] uppercase">
            Remind him
          </label>
          <input
            id="today-remind"
            value={note}
            onChange={(event) => setNote(event.target.value)}
            placeholder="Check the build and report…"
            className="border-input bg-background placeholder:text-muted-foreground/80 focus-visible:border-ring h-[38px] rounded-[10px] border px-3 text-ui outline-none"
          />
          <div className="flex flex-wrap gap-1.5">
            {choices.map((choice, index) => (
              <button
                key={choice.label}
                type="button"
                disabled={!note.trim() || busy}
                onClick={() => void remind(choice.minutes())}
                className={cn(
                  "h-7 rounded-[7px] border px-2.5 text-xs transition-colors disabled:opacity-60",
                  index === 0
                    ? "border-input bg-muted/70 text-foreground hover:bg-muted"
                    : "border-border text-muted-foreground hover:text-foreground",
                )}
              >
                {choice.label}
              </button>
            ))}
          </div>
        </form>
        <div className="border-border/80 mt-auto flex items-center gap-2.5 border-t pt-3">
          <KindTile>
            <Repeat />
          </KindTile>
          <span className="flex min-w-0 flex-1 flex-col gap-px">
            <span className="text-foreground/80 truncate text-ui">
              {standing.length ? `${standing.length} standing job${standing.length === 1 ? "" : "s"}` : "No standing jobs"}
            </span>
            <span className="text-muted-foreground/80 truncate text-ui-sm">
              {standing[0] ? `Next: ${standing[0].fires}` : "Things he should do every day or hour"}
            </span>
          </span>
          <button type="button" onClick={() => onNavigate("schedules")} className="text-foreground/80 hover:text-foreground text-xs">
            {standing.length ? "Open" : "Add"}
          </button>
        </div>
      </div>
    </Card>
  );
}

/* ── What changed ───────────────────────────────────────────────────────── */

interface Change {
  key: string;
  at: string;
  icon: ReactNode;
  what: string;
  detail: string;
  project: string;
  attention?: boolean;
  lens: Exclude<Lens, "all">;
  open?: () => void;
}

function WhatChanged({
  snap,
  timeline,
  from,
  query,
  onNavigate,
  onWiden,
}: {
  snap: BrainSnapshot;
  timeline: TimelineEvent[];
  from: number;
  query: string;
  onNavigate: (tab: Tab) => void;
  /** Look further back — offered when today is empty, so a quiet morning has somewhere to go. */
  onWiden?: () => void;
}) {
  const [lens, setLens] = useState<Lens>("all");
  const navigate = useNavigate();

  const changes = useMemo(() => {
    const messages = new Map(snap.messages.map((m) => [m.id, m]));

    const events = timeline
      .filter((e) => at(e.at) >= from)
      .filter((e) => matches(query, e.text))
      .sort((a, b) => at(b.at) - at(a.at));

    const out: Change[] = [];
    for (const event of events) {
      const id = typeof event.meta.id === "number" ? event.meta.id : undefined;
      if (event.kind === "message") {
        const message = id != null ? messages.get(id) : undefined;
        if (message?.kind === "stuck") {
          out.push({
            key: `m${id}`,
            at: event.at,
            icon: <CirclePause />,
            what: "Stopped a session at its budget",
            detail: "Waiting on you to carry on or raise the budget",
            project: "Session",
            attention: true,
            lens: "work",
            open: message.link ? () => navigate(message.link!) : undefined,
          });
          continue;
        }
        if (message?.kind === "asked") {
          out.push({
            key: `m${id}`,
            at: event.at,
            icon: <MessageCircleQuestion />,
            what: firstSentence(event.text.replace(/^I need an answer before I can carry on:\s*/, "Asked you: ")),
            detail: "A question in one of your chats",
            project: "",
            lens: "work",
            open: message.link ? () => navigate(message.link!) : undefined,
          });
          continue;
        }
        // Notes and reach-outs are the alerts log's business, not the day's story — and so is an
        // old "Finished something on …" output alert, from when tasks filed deliverables.
        continue;
      }
      if (event.kind === "memory") {
        out.push({
          key: `mem${id}`,
          at: event.at,
          icon: <Brain />,
          what: `Remembered: ${firstSentence(event.text, 110)}`,
          detail: event.meta.level === "core" ? "Front of mind" : "In recall",
          project: "",
          lens: "mind",
          open: () => onNavigate("memory"),
        });
        continue;
      }
      if (event.kind === "reminder") {
        out.push({
          key: `r${id}`,
          at: event.at,
          icon: <Bell />,
          what: `Reminder: ${firstSentence(event.text, 110)}`,
          detail: String(event.meta.status ?? ""),
          project: "",
          lens: "work",
          open: () => onNavigate("reminders"),
        });
      }
    }
    return out;
  }, [timeline, from, query, snap, onNavigate, navigate]);

  const shown = changes.filter((c) => lens === "all" || c.lens === lens).slice(0, 7);

  return (
    <Card label="What changed">
      <CardHead
        action={
          <Segmented
            size="sm"
            label="Show"
            value={lens}
            onChange={setLens}
            options={[
              { value: "all", label: "All" },
              { value: "work", label: "Work" },
              { value: "mind", label: "Mind" },
            ]}
          />
        }
      >
        What changed {from >= since(0) ? "today" : "this week"}
      </CardHead>
      <div className="flex flex-col gap-px px-2 py-1.5">
        {shown.length === 0 ? (
          <div className="p-2">
            <Empty
              title="A quiet stretch"
              action={
                !query && onWiden ? (
                  <button type="button" onClick={onWiden} className={cn(BUTTON.secondary, BUTTON.small)}>
                    Show this week
                  </button>
                ) : undefined
              }
            >
              {query
                ? "Nothing here matches your search."
                : from >= since(0)
                  ? "Nothing has happened yet today."
                  : "Nothing has happened this week."}
            </Empty>
          </div>
        ) : (
          shown.map((change) => (
            <button
              key={change.key}
              type="button"
              onClick={change.open}
              disabled={!change.open}
              className={cn(
                "flex min-h-12 w-full items-start gap-3 rounded-[10px] px-2 py-1.5 text-left transition-colors",
                change.attention ? "bg-kith/[0.06] hover:bg-kith/10" : "hover:bg-muted/40",
                !change.open && "cursor-default",
              )}
            >
              <span className="text-muted-foreground/80 w-16 shrink-0 pt-1.5 text-right text-ui-sm tabular-nums">{time(change.at)}</span>
              <KindTile>{change.icon}</KindTile>
              <span className="flex min-w-0 flex-1 flex-col gap-1 pt-[5px]">
                <span className="text-foreground truncate text-ui">{change.what}</span>
                <span className="text-muted-foreground/80 truncate text-xs">{change.detail}</span>
              </span>
              <span className="text-muted-foreground max-w-[180px] shrink-0 truncate pt-1.5 text-ui-sm">{change.project}</span>
            </button>
          ))
        )}
      </div>
      <button
        type="button"
        onClick={() => onNavigate("lifetime")}
        className="border-border/80 text-foreground/80 hover:text-foreground mt-auto flex h-10 shrink-0 items-center border-t px-4 text-left text-xs"
      >
        Everything he's done is in Lifetime
      </button>
    </Card>
  );
}

/* ── His mind today ─────────────────────────────────────────────────────── */

function MindToday({ snap, from, onNavigate }: { snap: BrainSnapshot; from: number; onNavigate: (tab: Tab) => void }) {
  const remembered = snap.memories.filter((m) => at(m.created_at) >= from);
  const core = snap.memories.filter((m) => m.level === "core").length;
  const newest = [...(remembered.length ? remembered : snap.memories)].sort((a, b) => at(b.created_at) - at(a.created_at)).slice(0, 2);

  const stat = (n: number, label: string) => (
    <div className="border-border/80 bg-background flex flex-col gap-0.5 rounded-[10px] border px-3 py-2.5">
      <span className="text-xl font-[650] tabular-nums">{n}</span>
      <span className="text-muted-foreground/80 text-ui-sm">{label}</span>
    </div>
  );

  return (
    <Card label="His mind">
      <CardHead
        action={
          <button type="button" onClick={() => onNavigate("memory")} className="text-foreground/80 hover:text-foreground text-xs">
            Memory
          </button>
        }
      >
        His mind {from >= since(0) ? "today" : "this week"}
      </CardHead>
      <div className="grid grid-cols-2 gap-2 px-4 pt-3.5 pb-1.5">
        {stat(remembered.length, "remembered")}
        {stat(core, "front of mind")}
      </div>
      <Label className="px-4 pt-3 pb-1.5">{remembered.length ? "New memories" : "Latest memories"}</Label>
      <div className="flex flex-col gap-2 px-4 pb-4">
        {newest.map((memory, index) => (
          <button
            key={memory.id}
            type="button"
            onClick={() => onNavigate("memory")}
            className={cn(
              "flex flex-col gap-1.5 rounded-[10px] px-3 py-2.5 text-left transition-colors",
              index === 0 ? "bg-muted/60 hover:bg-muted" : "border-border/80 hover:bg-muted/40 border",
            )}
          >
            <span className="line-clamp-2 text-ui leading-[1.45]">{plain(memory.content)}</span>
            <span className="text-muted-foreground/80 flex gap-1.5 text-ui-xs">
              {memory.tags.slice(0, 3).map((tag) => (
                <span key={tag}>#{tag}</span>
              ))}
              <span className="flex-1" />
              <span>{time(memory.created_at)}</span>
            </span>
          </button>
        ))}
      </div>
    </Card>
  );
}

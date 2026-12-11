/** Lifetime's model: the timeline as things he did, grouped by day, with the runs folded.
 *
 * The timeline endpoint is tables merged by time — memories, reminders and the alerts he sent
 * you. Before anything is drawn, each event says what it was (a memory, a question he asked you,
 * a session he stopped), and each day's back-to-back events of the same kind on the same project
 * fold into one burst ("Remembered 2 things").
 *
 * It also had board tasks and the outputs they filed ("Finished something on …", folded per
 * task). Both went with the project board; an old output alert is now left out, like a note.
 *
 * The timeline arrives a page at a time (`fetchTimelinePage`), and the folding is done over every
 * page loaded so far rather than page by page: a page edge falls wherever the 500th event falls,
 * and a run cut in two by it would be two rows about the same thing. Joined first, it is one.
 *
 * Pure, so the folding is tested on its own (`lifetime-fold.test.ts`) and the screen only draws. */
import type { BrainSnapshot, Message, TimelineEvent, TimelinePage } from "@/lib/backend/brain";
import { dayKey, keyMidnight, midnight, msOf } from "./day-format";
import { projectMatcher } from "./project-mentions";

export type LifeKind = "memory" | "reminder" | "asked" | "stopped";
export type LifeFilter = "all" | "memory" | "reminders";

/** Which kind each filter chip shows. "All" is everything, including the questions he asked
 *  and the sessions he stopped, which have no chip of their own. */
export const FILTER_KIND: Record<Exclude<LifeFilter, "all">, LifeKind> = {
  memory: "memory",
  reminders: "reminder",
};

export interface LifeEvent {
  /** Unique and stable: kind and row id. */
  key: string;
  kind: LifeKind;
  ms: number;
  /** What it said. */
  text: string;
  /** The project's name, or "" for none. */
  project: string;
  projectId?: number;
  /** A reminder's status, as it stands now. */
  status?: string;
  /** A memory's level: core | recall. */
  level?: string;
  /** When a reminder fires, ISO. */
  fireAt?: string;
  /** Where a question or a stopped session lives — a chat. */
  link?: string;
}

const ASKED = /^I need an answer before I can carry on:\s*/;

type Snapshot = Pick<BrainSnapshot, "projects" | "messages">;

/** Every loaded page as one newest-first list, each event once.
 *
 * Pages follow a cursor (strictly older than the last event shown), so they do not overlap —
 * but a refetch can land between two of them, and an event drawn twice is a row that says
 * he did something twice. Deduped by kind and row id, which is what an event is. */
export function joinPages(pages: readonly Pick<TimelinePage, "events">[]): TimelineEvent[] {
  const seen = new Set<string>();
  const out: TimelineEvent[] = [];
  for (const page of pages) {
    for (const event of page.events) {
      const id = `${event.kind}:${String(event.meta.id ?? event.at)}`;
      if (seen.has(id)) continue;
      seen.add(id);
      out.push(event);
    }
  }
  return out;
}

/** What each chip counts over all of history, from the server's totals — or `null` when the
 *  server sent none (one from before paging), and the screen counts what it has loaded.
 *
 *  Questions and stops are messages, counted by what each was, as `toLifeEvents` reads them;
 *  notes, reach-outs and old output alerts are not on this screen, so "All" leaves them out too. */
export function chipTotals(page: Pick<TimelinePage, "totals" | "message_kinds"> | undefined): Record<LifeFilter, number> | null {
  if (!page?.totals || !page.message_kinds) return null;
  const { totals, message_kinds: said } = page;
  const out: Record<LifeFilter, number> = {
    all: 0,
    memory: totals.memory ?? 0,
    reminders: totals.reminder ?? 0,
  };
  out.all = out.memory + out.reminders + (said.asked ?? 0) + (said.stuck ?? 0);
  return out;
}

/** The timeline, as things he did — newest first. Notes and reach-outs are dropped: they are the
 *  inbox's business, and a note to you is not something he did. */
export function toLifeEvents(timeline: readonly TimelineEvent[], snap: Snapshot): LifeEvent[] {
  const projects = new Map(snap.projects.map((project) => [project.id, project]));
  const messages = new Map(snap.messages.map((message) => [message.id, message]));
  const mentions = projectMatcher(snap.projects);

  const inProject = (projectId: number | null | undefined) => {
    const project = projectId != null ? projects.get(projectId) : undefined;
    return project ? { project: project.name, projectId: project.id } : { project: "" };
  };
  /* A memory or a reminder belongs to nothing in the database, but he names the project he is
     writing about — the first one named is what the row is about. */
  const mentioned = (text: string) => {
    const [first] = mentions(text);
    return first ? { project: first.name, projectId: first.id } : { project: "" };
  };

  const out: LifeEvent[] = [];
  for (const event of timeline) {
    const id = typeof event.meta.id === "number" ? event.meta.id : undefined;
    const ms = msOf(event.at);
    const key = `${event.kind}:${id ?? event.at}`;

    if (event.kind === "message") {
      /* What it was, where it links and what project it is about. The timeline row carries them
         now; it used not to, and the snapshot's row was the only place to look — which holds the
         newest hundred messages, so a page from August would lose them. Either, then. */
      const message = id != null ? (messages.get(id) as (Message & { project_id?: number | null }) | undefined) : undefined;
      const link = message?.link ?? (typeof event.meta.link === "string" ? event.meta.link : undefined);
      const projectId = message?.project_id ?? (typeof event.meta.projectId === "number" ? event.meta.projectId : undefined);
      const said = message?.kind ?? (typeof event.meta.kind === "string" ? event.meta.kind : undefined);
      const kind = said ?? (ASKED.test(event.text) ? "asked" : "");
      if (kind === "asked") {
        out.push({ key, kind: "asked", ms, text: event.text.replace(ASKED, ""), link, ...inProject(projectId) });
      } else if (kind === "stuck") {
        out.push({ key, kind: "stopped", ms, text: event.text, link, ...inProject(projectId) });
      }
      continue;
    }
    if (event.kind === "memory") {
      out.push({ key, kind: "memory", ms, text: event.text, level: String(event.meta.level ?? ""), ...mentioned(event.text) });
      continue;
    }
    if (event.kind === "reminder") {
      out.push({
        key,
        kind: "reminder",
        ms,
        text: event.text,
        status: String(event.meta.status ?? ""),
        fireAt: typeof event.meta.fireAt === "string" ? event.meta.fireAt : undefined,
        ...mentioned(event.text),
      });
    }
  }
  return out.sort((a, b) => b.ms - a.ms);
}

/* ── Folding ────────────────────────────────────────────────────────────── */

/** One row on the screen: a single event, or a run of them. Events are newest first. */
export interface Burst {
  key: string;
  kind: LifeKind;
  project: string;
  events: LifeEvent[];
}

/** One day's events (newest first) as rows: back-to-back events of the same kind on the same
 *  project are one. */
export function foldDay(events: readonly LifeEvent[]): Burst[] {
  const out: Burst[] = [];
  for (const event of events) {
    const last = out[out.length - 1];
    if (last && last.kind === event.kind && last.project === event.project) {
      last.events.push(event);
      continue;
    }
    out.push({ key: "", kind: event.kind, project: event.project, events: [event] });
  }
  // Keyed by the run's oldest event: new things arrive at the newest end, so the key — and
  // whether you had the row open — survives the run growing.
  for (const burst of out) burst.key = `${burst.kind}:${burst.events[burst.events.length - 1]!.key}`;
  return out;
}

export interface DayGroup {
  /** `YYYY-MM-DD`, local. */
  key: string;
  midnight: number;
  /** Events that day, before folding — what "76 things" counts. */
  count: number;
  bursts: Burst[];
}

/** Events grouped by local day, newest day first, each day folded. */
export function buildDays(events: readonly LifeEvent[]): DayGroup[] {
  const sorted = [...events].sort((a, b) => b.ms - a.ms);
  const days: { key: string; events: LifeEvent[] }[] = [];
  for (const event of sorted) {
    const key = dayKey(event.ms);
    const last = days[days.length - 1];
    if (last && last.key === key) last.events.push(event);
    else days.push({ key, events: [event] });
  }
  return days.map((day) => ({
    key: day.key,
    midnight: keyMidnight(day.key),
    count: day.events.length,
    bursts: foldDay(day.events),
  }));
}

/* ── The 30-day strip ───────────────────────────────────────────────────── */

export interface StripDay {
  key: string;
  midnight: number;
  count: number;
  kinds: Partial<Record<LifeKind, number>>;
}

/** The last `days` local days, oldest first and today last, with how much happened on each. */
export function activityStrip(events: readonly LifeEvent[], now = Date.now(), days = 30): StripDay[] {
  const today = new Date(midnight(now));
  const slots: StripDay[] = [];
  for (let back = days - 1; back >= 0; back--) {
    // Stepped by calendar day, not by 24 hours, so a daylight-saving night lands on its midnight.
    const day = new Date(today.getFullYear(), today.getMonth(), today.getDate() - back).getTime();
    slots.push({ key: dayKey(day), midnight: day, count: 0, kinds: {} });
  }
  const byKey = new Map(slots.map((slot) => [slot.key, slot]));
  for (const event of events) {
    const slot = byKey.get(dayKey(event.ms));
    if (!slot) continue;
    slot.count += 1;
    slot.kinds[event.kind] = (slot.kinds[event.kind] ?? 0) + 1;
  }
  return slots;
}

const KIND_WORDS: [LifeKind, string, string][] = [
  ["memory", "memory", "memories"],
  ["reminder", "reminder", "reminders"],
  ["asked", "question", "questions"],
  ["stopped", "stop", "stops"],
];

/** "4 memories · 4 reminders · 2 questions". */
export function breakdown(kinds: Partial<Record<LifeKind, number>>): string {
  return KIND_WORDS.filter(([kind]) => kinds[kind])
    .map(([kind, one, many]) => `${kinds[kind]} ${kinds[kind] === 1 ? one : many}`)
    .join(" · ");
}

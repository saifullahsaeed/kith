/**
 * What the Projects list is made of, before any of it is drawn: one row per project, the order
 * it sorts in, and whether it folds away as empty.
 *
 * Kept apart from the component because every one of these is a rule somebody will want to
 * check — "why did placeholder fold away" — and a rule buried in JSX can only be checked by
 * looking at the screen.
 *
 * A project is a workspace: its folder, its chats, what he keeps about it. The task counts, the
 * summary tiles that filtered by them and the "No project" tray of loose tasks went with the
 * project board.
 */
import type { BrainSnapshot } from "@/lib/backend/brain";
import type { ConversationSummary } from "@/lib/backend";
import type { ProjectRef } from "./types";

type Project = BrainSnapshot["projects"][number];

export type SortKey = "recent" | "name";

export const SORTS: readonly { value: SortKey; label: string }[] = [
  { value: "recent", label: "Most recently active" },
  { value: "name", label: "Name, A to Z" },
];

export interface Row {
  ref: ProjectRef;
  project: Project;
  name: string;
  /** One line of plain text: the list has no room for his Markdown, and a link inside a row
   *  that is itself a button would be a button inside a button. */
  description: string;
  directory: string | null;
  /** Its conversations, newest first. */
  chats: ConversationSummary[];
  /** Epoch ms of the last thing that happened in it: the project changing or a conversation being
   *  added to — whichever is latest. */
  lastActive: number;
  /** No conversations at all: an empty project. These fold into one line rather than taking a
   *  row each to say nothing. */
  empty: boolean;
}

export const ms = (iso: string | undefined | null): number => {
  if (!iso) return 0;
  const at = new Date(iso).getTime();
  return Number.isNaN(at) ? 0 : at;
};

/** One line of plain text from his Markdown: no emphasis marks, code ticks, headings or link
 *  targets, and no line breaks. */
export function plainLine(text: string): string {
  return text
    .replace(/```[\s\S]*?```/g, " ")
    .replace(/!\[([^\]]*)\]\([^)]*\)/g, "$1")
    .replace(/\[([^\]]+)\]\([^)]+\)/g, "$1")
    .replace(/[*_`#>]+/g, "")
    .replace(/\s+/g, " ")
    .trim();
}

/**
 * A project as the list reads it.
 *
 * `chatsKnown` is false while the conversations listing is still loading. Until it arrives a
 * project is *not* called empty: folding it on a guess and then un-folding it a moment later,
 * when its conversations turn up, is a row jumping under your pointer.
 */
export function rowFor(project: Project, chats: ConversationSummary[], chatsKnown = true): Row {
  const sorted = [...chats].sort((a, b) => ms(b.updatedAt) - ms(a.updatedAt));
  const lastActive = Math.max(ms(project.updated_at), ms(sorted[0]?.updatedAt));
  return {
    ref: project.id,
    project,
    name: project.name,
    description: plainLine(project.description ?? ""),
    directory: project.directory,
    chats: sorted,
    lastActive,
    empty: chatsKnown && sorted.length === 0,
  };
}

/** Sorted by `key`, ties broken by recency and then name. */
export function sortRows(rows: Row[], key: SortKey): Row[] {
  const byName = (a: Row, b: Row) => a.name.localeCompare(b.name, undefined, { sensitivity: "base" });
  const byRecent = (a: Row, b: Row) => b.lastActive - a.lastActive;
  return [...rows].sort((a, b) => (key === "name" ? byName(a, b) : byRecent(a, b) || byName(a, b)));
}

export interface Group {
  key: "all";
  rows: Row[];
}

/**
 * The list as the page shows it: one group per tab, with the empty projects returned apart, as
 * `folded`, for the page to show as one line. Rows keep the order they arrive in.
 *
 * Active projects used to split by what their tasks needed — a plan waiting on you, work in
 * progress, quiet. That was the board's question; with the board gone every tab is one group.
 */
export function groupRows(rows: Row[]): { groups: Group[]; folded: Row[] } {
  return {
    groups: [{ key: "all", rows: rows.filter((row) => !row.empty) }],
    folded: rows.filter((row) => row.empty),
  };
}

const midnight = (d: Date) => new Date(d.getFullYear(), d.getMonth(), d.getDate()).getTime();

/** "Sep 22", with the year only when it is not this one. */
export function shortDate(at: number, now = Date.now(), locale?: string): string {
  if (!at) return "";
  const date = new Date(at);
  const sameYear = date.getFullYear() === new Date(now).getFullYear();
  return date.toLocaleDateString(locale, sameYear ? { month: "short", day: "numeric" } : { month: "short", day: "numeric", year: "numeric" });
}

/**
 * When something last happened, at the grain a list wants: "Today, 1:09 PM" while it is today
 * (the hour is the useful part then), "Yesterday", then a short date.
 */
export function whenLabel(at: number, now = Date.now(), locale?: string): string {
  if (!at) return "";
  const days = Math.round((midnight(new Date(now)) - midnight(new Date(at))) / 86_400_000);
  if (days <= 0) return `Today, ${new Date(at).toLocaleTimeString(locale, { hour: "numeric", minute: "2-digit" })}`;
  if (days === 1) return "Yesterday";
  return shortDate(at, now, locale);
}

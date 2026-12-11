/**
 * The project page's decisions, apart from its drawing: which conversations a filter keeps, what
 * a transcript says you asked for, which files it wrote. Pure, so each one is tested on its own
 * rather than through the UI.
 */
import type { ConversationSummary, StoredTurn } from "@/lib/backend/conversations";

/* ── Dates, the way the boards write them ──────────────────────────────────
 *
 * "Sep 22", not "September 22" and not "Monday". `dayLabel` names the weekday for the last six
 * days, which reads well in a feed grouped by day and badly in a column of rows, where "Monday"
 * beside "Sep 18" asks you to work out which came first. */

const DAY = 86_400_000;

function midnight(d: Date): number {
  return new Date(d.getFullYear(), d.getMonth(), d.getDate()).getTime();
}

/** Today, Yesterday, or "Sep 22" — with the year only when it is not this one. */
export function shortDay(iso: string, now = new Date()): string {
  const at = new Date(iso);
  if (Number.isNaN(at.getTime())) return "";
  const days = Math.round((midnight(now) - midnight(at)) / DAY);
  if (days <= 0) return "Today";
  if (days === 1) return "Yesterday";
  return at.toLocaleDateString("en-US", {
    month: "short",
    day: "numeric",
    ...(at.getFullYear() === now.getFullYear() ? {} : { year: "numeric" }),
  });
}

/** "1:09 PM". */
export function clock(iso: string): string {
  const at = new Date(iso);
  if (Number.isNaN(at.getTime())) return "";
  return at.toLocaleTimeString("en-US", { hour: "numeric", minute: "2-digit" });
}

/** A row's date: the time when it was today, the day otherwise. "Today, 1:09 PM" / "Sep 23". */
export function rowWhen(iso: string, now = new Date()): string {
  const day = shortDay(iso, now);
  return day === "Today" ? `Today, ${clock(iso)}` : day;
}

/** The day *and* the time, for a detail pane where both are wanted. "Today, 9:40 AM". */
export function dayAndClock(iso: string, now = new Date()): string {
  const day = shortDay(iso, now);
  return day ? `${day}, ${clock(iso)}` : "";
}

/* ── Conversations ──────────────────────────────────────────────────────── */

export type ChatFilter = "all" | "working" | "waiting";

/** Waiting on you outranks working: it is the one of the two that needs something from you. */
export function chatState(one: ConversationSummary): "working" | "waiting" | "idle" {
  if (one.waiting) return "waiting";
  if (one.working) return "working";
  return "idle";
}

export function filterChats(items: ConversationSummary[], filter: ChatFilter, text: string): ConversationSummary[] {
  const q = text.trim().toLowerCase();
  return items.filter((one) => {
    if (filter !== "all" && chatState(one) !== filter) return false;
    if (!q) return true;
    return one.title.toLowerCase().includes(q) || one.lastSaid.toLowerCase().includes(q);
  });
}

/** A title that is a pasted link reads as a link — set in mono, as the board draws it. */
export function looksLikeALink(title: string): boolean {
  return /^<?(https?:\/\/|[a-z0-9-]+\.[a-z]{2,}\/)/i.test(title.trim());
}

/** The text of a stored turn's prose, joined. */
function proseOf(turn: StoredTurn): string {
  return turn.parts
    .flatMap((part) => (part.kind === "text" ? [part.text] : []))
    .join(" ")
    .replace(/\s+/g, " ")
    .trim();
}

/** "ok", "hey", "keep going" — a turn of the conversation, not a thing anybody asked for. */
const SHORT_REPLY =
  /^(ok(ay)?|k|yes|yeah|yep|no|nope|hey|hi|hello|thanks?( you)?|thx|ty|nice|great|cool|good|perfect|sure|go( on| ahead)?|continue|keep going|carry on|do it|done|proceed|next)[\s.!?]*$/i;

/**
 * What you asked for in a conversation, in order — the turns you typed, minus the ones that only
 * kept it moving. Counted rather than silently dropped, so the list does not pass for the whole
 * conversation. Harness turns (`system`) are not yours and are not here.
 */
export function whatYouAsked(timeline: StoredTurn[]): { asks: { at: string; text: string }[]; left: number } {
  const asks: { at: string; text: string }[] = [];
  let left = 0;
  for (const turn of timeline) {
    if (turn.role !== "user") continue;
    const text = proseOf(turn);
    if (!text) continue;
    if (SHORT_REPLY.test(text) || text.length < 4) {
      left += 1;
      continue;
    }
    asks.push({ at: turn.at ?? "", text });
  }
  return { asks, left };
}

/**
 * The files he wrote in a conversation, newest first, once each — read off the write and edit
 * calls the transcript already holds. Only what the page of transcript in hand covers: the
 * caller says so when the page is not the whole conversation.
 */
export function filesWritten(timeline: StoredTurn[]): { path: string; at: string }[] {
  const seen = new Map<string, string>();
  for (const turn of timeline) {
    if (turn.role !== "assistant") continue;
    for (const part of turn.parts) {
      if (part.kind !== "tool") continue;
      const args = part.arguments ?? {};
      const paths: unknown[] =
        part.name === "write_file" || part.name === "edit_file"
          ? [args.path]
          : part.name === "edit_files" && Array.isArray(args.edits)
            ? (args.edits as Record<string, unknown>[]).map((edit) => edit?.path ?? args.path)
            : [];
      for (const path of paths) {
        if (typeof path !== "string" || !path) continue;
        // Re-inserted so the map's order is "last written", which is the order the list wants.
        seen.delete(path);
        seen.set(path, turn.at ?? "");
      }
    }
  }
  return [...seen.entries()].map(([path, at]) => ({ path, at })).reverse();
}

/** A path as it reads inside its project: relative to the folder when it is in it, `~` for home. */
export function insideProject(path: string, directory: string | null | undefined): string {
  if (directory) {
    const root = directory.replace(/\/+$/, "");
    if (path.startsWith(`${root}/`)) return path.slice(root.length + 1);
  }
  return homeShort(path);
}

/** `/Users/me/…` → `~/…`. */
export function homeShort(path: string): string {
  return path.replace(/^\/Users\/[^/]+/, "~");
}

/* ── Text ───────────────────────────────────────────────────────────────── */

/** One paragraph of plain text from his markdown, for a clamped line where markup would show. */
export function plainText(text: string): string {
  return text
    .replace(/```[\s\S]*?```/g, " ")
    .replace(/!\[[^\]]*\]\([^)]*\)/g, " ")
    .replace(/\[([^\]]+)\]\([^)]+\)/g, "$1")
    .replace(/^#{1,6}\s+/gm, "")
    .replace(/^\s*[-*+]\s+/gm, "")
    .replace(/[*_~>]+/g, "")
    .replace(/\s+/g, " ")
    .trim();
}

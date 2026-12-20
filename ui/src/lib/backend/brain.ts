/** Client for the control panel — reading and curating Kith's whole database. */

export interface Memory {
  id: number;
  content: string;
  tags: string[];
  importance: number;
  level: string;
  created_at: string;
}
export interface Project {
  id: number;
  name: string;
  description: string;
  status: string; // active | done | paused | archived
  /**
   * The folder this project's work happens in, or null for a project with no files.
   *
   * The server has always sent it and nothing here declared it, so the one fact that decides
   * where every file he writes lands was invisible in the interface. That is how a project
   * spent a run pointed at a folder that had been deleted, and how `job/the-app` quietly
   * resolved to an empty `~/Kith/job/the-app` instead of the codebase on the Desktop —
   * both diagnosable in a second if the path had been on screen.
   */
  directory: string | null;
  created_at: string;
  updated_at: string;
}
/* Restored. Commit 3d18366 ("Remove the tools he wrote for himself") deleted 53 lines from
 * this file to take out `CustomTool`, and took these five with it — all of them still
 * referenced by `BrainSnapshot` below, and none of them declared anywhere else. That left
 * `tsc` failing on five undeclared names, which meant `npm run build` (`tsc -b && vite build`)
 * never reached vite: the app still ran, because the dev server transpiles without checking
 * types, so nothing said anything until a build was asked for.
 *
 * Taken verbatim from 3d18366^ rather than rewritten from how they are used. These describe
 * rows the server sends, and guessing their shape from the three fields the panel happens to
 * read is how a type stops matching the thing it is typing. */

export interface Reminder {
  id: number;
  fire_at: string;
  note: string;
  status: string;
  created_at: string;
  fires: string;
}

export interface Message {
  id: number;
  body: string;
  kind: string;
  read: number;
  /** An in-app path like "/chat/<id>" when this is about something you can open. */
  link: string | null;
  sender: string;
  created_at: string;
}

export interface Schedule {
  id: number;
  note: string;
  /** Which chat this standing job wakes. Null for one bound to nothing, which can wake any. */
  conversation_id: string | null;
  every_minutes: number | null;
  daily_at: string | null;
  next_fire: string;
  last_fired: string | null;
  status: string;
  created_at: string;
  fires: string;
}

export interface BrainSnapshot {
  counts: Record<string, number>;
  memories: Memory[];
  reminders: Reminder[];
  messages: Message[];
  schedules: Schedule[];
  projects: Project[];
}

export type TimelineKind = "memory" | "tool" | "reminder" | "message";
export interface TimelineEvent {
  kind: TimelineKind;
  at: string;
  text: string;
  meta: Record<string, unknown>;
}

export async function fetchBrain(): Promise<BrainSnapshot> {
  const res = await fetch("/api/brain");
  if (!res.ok) throw new Error(`/api/brain ${res.status}`);
  return (await res.json()) as BrainSnapshot;
}

/** One page of the lifetime, newest first — `GET /api/brain/timeline?page=1&before=…`. */
export interface TimelinePage {
  events: TimelineEvent[];
  /** Whether anything older than this page's last event exists. */
  has_more: boolean;
  /** How many of each kind there are over all of history, not this page. `null` from a server
   *  that predates paging. */
  totals: Partial<Record<TimelineKind, number>> | null;
  /** Every message counted by what it was (`asked`, `stuck`, `note`…), all history. */
  message_kinds: Record<string, number> | null;
  /** When the first thing happened, ISO, or `null` for an empty mind (or an older server). */
  oldest: string | null;
}

/** A page of the lifetime: everything strictly older than `before` (the newest page without it).
 *
 * Always asks for a page (`page=1`), because the bare endpoint is the old array of the newest
 * 500 and stays that way for anything that calls it bare. A server from before paging ignores
 * the parameters and answers that array; it is taken as the one and only page, so the screen
 * shows what it can rather than asking for "older" forever and getting the same 500 back. */
export async function fetchTimelinePage({ before, limit }: { before?: string; limit?: number } = {}): Promise<TimelinePage> {
  const params = new URLSearchParams({ page: "1" });
  if (before) params.set("before", before);
  if (limit) params.set("limit", String(limit));
  const res = await fetch(`/api/brain/timeline?${params}`);
  if (!res.ok) throw new Error(`/api/brain/timeline ${res.status}`);
  const body = (await res.json()) as TimelinePage | TimelineEvent[];
  if (Array.isArray(body)) return { events: body, has_more: false, totals: null, message_kinds: null, oldest: null };
  return body;
}

export async function deleteBrainItem(kind: string, key: string | number): Promise<void> {
  const res = await fetch(`/api/brain/${kind}/${encodeURIComponent(String(key))}`, {
    method: "DELETE",
  });
  if (!res.ok) throw new Error(`delete ${kind}/${key} failed`);
}

export async function setMemoryLevel(id: number, level: string): Promise<void> {
  const res = await fetch(`/api/brain/memory/${id}/level`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ level }),
  });
  if (!res.ok) throw new Error("set level failed");
}

export async function createBrainItem(kind: string, data: Record<string, unknown>): Promise<void> {
  const res = await fetch(`/api/brain/${kind}`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(data),
  });
  if (!res.ok) throw new Error(`create ${kind} failed`);
}

export async function updateBrainItem(
  kind: string,
  key: string | number,
  data: Record<string, unknown>,
): Promise<void> {
  const res = await fetch(`/api/brain/${kind}/${encodeURIComponent(String(key))}`, {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(data),
  });
  if (!res.ok) throw new Error(`update ${kind} failed`);
}

export interface WorkspaceEntry {
  name: string;
  type: "dir" | "file";
  size: number;
  /** Seconds since the epoch. Zero when the container couldn't say. */
  modified: number;
}

export async function fetchWorkspace(
  path: string,
): Promise<{ path: string; entries: WorkspaceEntry[] }> {
  const res = await fetch(`/api/workspace?path=${encodeURIComponent(path)}`);
  if (!res.ok) {
    const err = (await res.json().catch(() => ({}))) as { error?: string };
    throw new Error(err.error || "couldn't list that folder");
  }
  return (await res.json()) as { path: string; entries: WorkspaceEntry[] };
}

/** One of the files a name turned out to match. */
export interface Candidate {
  /** How to show it — guaranteed by the server to differ from the others in the list. */
  name: string;
  /** Absolute, and what to ask for to open this one rather than another. */
  path: string;
}

/**
 * A name that matched several files.
 *
 * Its own class because the answer to it is a list, not a sentence. The server refuses rather
 * than guessing — opening the wrong `system.json` silently is worse than asking — and the
 * question it asks, "say which one", was unanswerable in the interface: the path came out of
 * his prose, so there is nothing for a person to correct. Carrying the matches lets the viewer
 * offer them.
 */
export class AmbiguousPath extends Error {
  // Declared and assigned rather than a constructor parameter property: this project builds
  // with `erasableSyntaxOnly`, which rules those out.
  candidates: Candidate[];

  constructor(message: string, candidates: Candidate[]) {
    super(message);
    this.name = "AmbiguousPath";
    this.candidates = candidates;
  }
}

export async function fetchWorkspaceFile(
  path: string,
  projectId?: number | null,
): Promise<{ path: string; content: string }> {
  const q = new URLSearchParams({ path });
  if (projectId != null) q.set("projectId", String(projectId));
  const res = await fetch(`/api/workspace/file?${q}`);
  if (!res.ok) {
    const err = (await res.json().catch(() => ({}))) as {
      error?: string;
      candidates?: Candidate[];
    };
    const said = err.error || "couldn't read that file";
    if (err.candidates?.length) throw new AmbiguousPath(said, err.candidates);
    throw new Error(said);
  }
  return (await res.json()) as { path: string; content: string };
}

/** Write a file back, for the one surface that edits one: the design editor. */
export async function saveWorkspaceFile(
  path: string,
  content: string,
  projectId?: number | null,
): Promise<{ path: string }> {
  const res = await fetch("/api/workspace/file", {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ path, content, projectId: projectId ?? undefined }),
  });
  if (!res.ok) {
    const err = (await res.json().catch(() => ({}))) as { error?: string };
    throw new Error(err.error || "couldn't save that file");
  }
  return (await res.json()) as { path: string };
}

/** The design system a screen is drawn in — resolved server-side, where every folder is
 *  reachable. An empty path is the ordinary answer for a workspace with no system. */
export async function fetchDesignSystem(
  projectId?: number | null,
): Promise<{ path: string; content: string; conventions: string; components?: Record<string, unknown> }> {
  const q = new URLSearchParams();
  if (projectId != null) q.set("projectId", String(projectId));
  const res = await fetch(`/api/design-system?${q}`);
  if (!res.ok) return { path: "", content: "", conventions: "" };
  // `conventions` and the part files sit beside the system. Neither can be derived from
  // `content`, which is why the route returns them rather than leaving the interface to look.
  const body = (await res.json()) as {
    path: string;
    content: string;
    conventions?: string;
    components?: Record<string, unknown>;
  };
  return { ...body, conventions: body.conventions ?? "" };
}

/** What he last asked you to look at — a board, so far — or null. The designs come with it, so
 *  opening it needs nothing else. */
export async function fetchShowing(): Promise<{
  /** `"canvas"`, or `"board"` from a window older than canvases. */
  kind: string;
  /** A canvas's slug, or `"adhoc-<id>"` for a temporary view of `designs`. A `board` is
   *  `"chat-<id>"`, or `"task-<id>"` from before tasks were removed. */
  board: string;
  designs: { file: string; title: string }[];
  projectId: number | null;
  note: string;
  at: string;
  conversation: string;
  /** He asked for the whole tab rather than the chat's column. */
  full?: boolean;
  /** The chat at the top of that conversation's agent tree (itself, for a chat). */
  root?: string;
  /** Where on the canvas his view goes: `{page}`, or `{file, play?}`. */
  focus?: { page: string } | { file: string; play?: boolean } | null;
} | null> {
  const res = await fetch("/api/showing");
  if (!res.ok) return null;
  return ((await res.json()) as { showing: never }).showing ?? null;
}

/** Take it, so relaunching the app does not reopen a board from last Tuesday. */
export async function takeShowing(): Promise<void> {
  await fetch("/api/showing", { method: "DELETE" }).catch(() => {});
}

/**
 * Just the projects — names, statuses, folders.
 *
 * `fetchBrain` is the whole database: 303KB when this was written. A list that groups
 * conversations by project needs 5.5KB of that, and asking for the rest on every change that
 * invalidates the snapshot re-sent most of a megabyte for the browser to parse and discard.
 */
export async function fetchProjects(): Promise<Project[]> {
  const response = await fetch("/api/projects");
  if (!response.ok) throw new Error(`/api/projects returned ${response.status}`);
  const body = (await response.json()) as { projects?: Project[] };
  return body.projects ?? [];
}

/** Just the standing jobs. `fetchBrain` is the whole database; the Work panel needs this array. */
export async function fetchSchedules(): Promise<Schedule[]> {
  const response = await fetch("/api/schedules");
  if (!response.ok) throw new Error(`/api/schedules returned ${response.status}`);
  const body = (await response.json()) as { schedules?: Schedule[] };
  return body.schedules ?? [];
}

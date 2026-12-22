/**
 * Terminals beside a chat: the server's list of them, which one is in front, and how a Run button
 * gets a command into one.
 *
 * Two kinds of thing in one list — a shell that can be typed into, and a command he left running
 * that cannot — because to whoever is looking they are the same: something running, with output to
 * read and a way to end it. The server says which is which (`kind`) and whose it is (`by`).
 *
 * The shells live in the server, not here. The column mounts only the tab on screen, so a panel
 * comes and goes while its terminals carry on, and draws again from what the server kept.
 */
import { create } from "zustand";

import { keys } from "@/lib/query-keys";
import { queryClient } from "@/lib/query";

export interface Session {
  id: string;
  name: string;
  /** A `process` runs with nothing to answer it, so it cannot be typed into. */
  kind: "terminal" | "process";
  by: "you" | "kith";
  conversation: string;
  cwd: string;
  /** What it is running, or was last asked to. */
  command: string;
  /** The block that was run here, exactly as the page sent it, until it ends. */
  ran: string;
  alive: boolean;
  /** Something is running in it right now. */
  busy: boolean;
  startedAt: number;
  exitCode: number | null;
  /** You pressed stop on it. */
  stopped?: boolean;
}

/** The last size a terminal was drawn at, so a new one is born that wide rather than redrawn. */
let drawn = { cols: 100, rows: 30 };

export function drawnAt(size: { cols: number; rows: number }): void {
  drawn = size;
}

async function ask<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(`/api/terminals${path}`, init);
  const body = (await response.json().catch(() => null)) as (T & { error?: string }) | null;
  if (!response.ok || !body) throw new Error(body?.error || "The terminal did not answer.");
  return body;
}

const post = (body: unknown): RequestInit => ({
  method: "POST",
  headers: { "Content-Type": "application/json" },
  body: JSON.stringify(body),
});

/** A conversation's sessions, oldest first. Empty for a server that has no terminals yet. */
export async function fetchSessions(conversationId: string): Promise<Session[]> {
  const response = await fetch(`/api/terminals?conversation=${encodeURIComponent(conversationId)}`);
  if (!response.ok) return [];
  const body = (await response.json()) as { terminals?: Session[] } | null;
  return body?.terminals ?? [];
}

export const openTerminal = (conversation: string) => ask<Session>("", post({ conversation, ...drawn }));

/** What came of pressing Run. `ask` is a command that cannot be undone, and nothing has run. */
export type RunAnswer =
  | { ask: string; command: string; terminal?: undefined }
  | { ask?: undefined; terminal: Session; typed: boolean };

export const runBlock = (conversation: string, command: string, confirmed = false) =>
  ask<RunAnswer>("/run", post({ conversation, command, confirmed, ...drawn }));

export const typeInto = (id: string, data: string) => ask(`/${id}/input`, post({ data }));

export const sizeOf = (id: string, size: { cols: number; rows: number }) => ask(`/${id}/size`, post(size));

export const endSession = (id: string) => ask(`/${id}`, { method: "DELETE" });

export interface Printed {
  from: number;
  to: number;
  bytes: Uint8Array;
  ended: boolean;
  exitCode: number | null;
  /** There is more straight behind it, printed at another size or past what one answer carries. */
  more: boolean;
  /** The size it was printed for; 0 for a log, which has none. */
  cols: number;
  rows: number;
}

/** Null when there is no such session any more. */
export async function readOutput(id: string, from: number, wait: boolean, signal: AbortSignal): Promise<Printed | null> {
  const response = await fetch(`/api/terminals/${id}/output?from=${from}${wait ? "&wait=1" : ""}`, { signal });
  if (response.status === 404) return null;
  if (!response.ok) throw new Error(String(response.status));
  const body = (await response.json()) as Omit<Printed, "bytes"> & { data: string };
  return { ...body, bytes: Uint8Array.from(atob(body.data), (char) => char.charCodeAt(0)) };
}

/**
 * Keys, sent in the order they were pressed.
 *
 * One request at a time: two in flight can arrive the wrong way round, and `ls` typed quickly
 * becomes `sl`. What is pressed while one is out goes together in the next.
 */
export function typist(id: string, onLost: () => void): (data: string) => void {
  let held = "";
  let sending = false;
  const send = async () => {
    sending = true;
    while (held) {
      const data = held;
      held = "";
      try {
        await typeInto(id, data);
      } catch {
        held = "";
        onLost();
      }
    }
    sending = false;
  };
  return (data) => {
    held += data;
    if (!sending) void send();
  };
}

/* ── which one is in front ─────────────────────────────────────────────── */

type Front = {
  /** The session in front, by id. Unset, or gone, means the newest. */
  active?: string;
  /** Bumped on every request to show one, so the column switches to Terminal even when that
   *  session was already the one in front. */
  asked: number;
};

const NONE: Front = { asked: 0 };

type TerminalPanelState = {
  hosts: Record<string, Front>;
  show: (host: string, id: string) => void;
};

/** Keyed by the chat tab, like the files open beside it. */
export const useTerminalPanel = create<TerminalPanelState>((set) => ({
  hosts: {},
  show: (host, active) =>
    set((state) => ({
      hosts: { ...state.hosts, [host]: { active, asked: (state.hosts[host]?.asked ?? 0) + 1 } },
    })),
}));

export function useFront(host: string): Front {
  return useTerminalPanel((state) => state.hosts[host] ?? NONE);
}

/** Put a session the server just answered with into the list, ahead of the refetch it causes. */
export function listed(session: Session): void {
  queryClient.setQueryData<Session[]>(keys.terminals(session.conversation), (held = []) =>
    held.some((one) => one.id === session.id)
      ? held.map((one) => (one.id === session.id ? session : one))
      : [...held, session],
  );
}

/* ── what can be run ───────────────────────────────────────────────────── */

const SHELLS = new Set([
  "bash",
  "sh",
  "zsh",
  "shell",
  "console",
  "terminal",
  "shellscript",
  "shell-session",
  "shellsession",
]);

/** Whether a fenced block is something a shell runs, going by the language it was given. A block
 *  with no language is not guessed at: half of those are output. */
export function isShell(language: string | undefined): boolean {
  return SHELLS.has((language ?? "").trim().toLowerCase());
}

/** Whether a block is all there, going by the reply so far: what is drawn has its closing fence
 *  right behind it. Half a command is a different command, and the page draws one word by word. */
export function hasClosed(code: string | undefined, reply: string): boolean {
  const drawn = (code ?? "").trimEnd();
  if (!drawn) return false;
  for (let at = reply.indexOf(drawn); at >= 0; at = reply.indexOf(drawn, at + 1)) {
    if (/^\s*\n\s*(```|~~~)/.test(reply.slice(at + drawn.length))) return true;
  }
  return false;
}

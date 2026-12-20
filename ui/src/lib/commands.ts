/**
 * What `/` can do.
 *
 * Everything here was already possible and none of it was reachable without asking him in
 * prose and hoping. Folding is the clearest case: a turn folds itself when the window gets
 * tight, so the one moment you want it — before sending something long into a conversation you
 * know is bloated — is the one moment it will not happen, and the fold lands in the middle of
 * the turn you were waiting on instead.
 *
 * Definitions only. The menu, the filtering and the keyboard handling are assistant-ui's
 * (`unstable_useSlashCommandAdapter`), so this is a table rather than a widget.
 */

import { wireFiles } from "@/lib/attachments";
import type { ContextLedger } from "@/lib/backend/types";

export interface CommandResult {
  /** Said back in the composer's own status line. Empty when there is nothing to report. */
  note: string;
  /** The window as the fold left it. The meter reads the last *turn's* reading, and a fold is
   *  not a turn — so without this the one command whose purpose is to make that number smaller
   *  leaves it untouched until the next thing you send. Absent when the server had no earlier
   *  reading to adjust, which on a conversation that has never had a turn is the truth. */
  reading?: ContextLedger;
}

/**
 * What `/design` puts in the composer.
 *
 * A `/skill` command already exists for every installed skill and writes "Read the X skill and
 * use it for this: ". For designing that is not enough, and the gap is the whole reason this
 * command exists: the skill tells him *how* to write a screen, and what a person asking for
 * design actually wants is several of them, each its own file, shown together — because that is
 * what puts them on a board next to each other. Asked without that, he does the reasonable thing
 * and writes one screen, or writes prose about screens, and the board stays empty.
 *
 * It used to ask for each file "attached to a task as a file deliverable" (tasks went with the
 * project board), then for files under screens/ shown with `show_canvas` (the canvas is a titled
 * board of its own now, filled artboard by artboard). `LEGACY_DESIGN_PROMPTS` keeps the old
 * wordings, verbatim, so a message sent with one still reads as `/design`.
 *
 * Written into the composer rather than sent, like `/skill`: "design this" is the start of a
 * request and sending it alone would make him guess the subject.
 */
export const DESIGN_PROMPT =
  "Read the designing-a-screen skill first. Give me a few options rather than one — open a " +
  "canvas for them and give each its own artboard file, checked with the skill's check script, " +
  "so they land side by side on the canvas. Here is what I want: ";

/** What `/design` wrote before, for transcripts that hold it. Never edited: matched verbatim. */
export const LEGACY_DESIGN_PROMPTS: readonly string[] = [
  "Read the designing-a-screen skill first. Give me a few options rather than one — each its " +
    "own HTML file under screens/, checked with the skill's check script, and each attached to a " +
    "task as a file deliverable so they land on the canvas together — then show_canvas. Here is " +
    "what I want: ",
  "Read the designing-a-screen skill first. Give me a few options rather than one — each its " +
    "own HTML file under screens/, checked with the skill's check script — then show_canvas with " +
    "all of them, so they land on the canvas together. Here is what I want: ",
];

export async function foldNow(conversationId: string): Promise<CommandResult> {
  if (!conversationId) return { note: "Nothing to fold — this conversation has not started." };
  const response = await fetch(`/api/chat/${conversationId}/fold`, { method: "POST" });
  if (!response.ok) return { note: "Could not fold it." };
  const body = (await response.json()) as {
    folded?: boolean;
    note?: string;
    fromChars?: number;
    toChars?: number;
    reading?: ContextLedger | null;
  };
  if (!body.folded) return { note: body.note ?? "Nothing to fold." };
  // Characters, not tokens: it is what the server measured, and dividing by four to sound
  // precise would be inventing a figure.
  const saved = Math.max(0, (body.fromChars ?? 0) - (body.toChars ?? 0));
  return {
    note: `Folded — ${saved.toLocaleString()} characters summarised.`,
    reading: body.reading ?? undefined,
  };
}

export async function stopTurn(conversationId: string): Promise<CommandResult> {
  if (!conversationId) return { note: "" };
  const response = await fetch(`/api/chat/${conversationId}/stop`, { method: "POST" });
  const body = response.ok ? ((await response.json()) as { stopping?: boolean }) : {};
  return { note: body.stopping ? "Stopping." : "Nothing is running." };
}

/**
 * Say something to the turn already running, instead of killing it.
 *
 * Returns whether it landed. `false` means nothing was running — not a failure, and the caller
 * should send the text as an ordinary message, which is the same thing the person meant one
 * round later.
 *
 * The alternative until now was Stop, which throws away everything the turn had worked out and
 * starts the next one from a cold prompt. That is a fire alarm; this is a steering wheel.
 */
export async function steerTurn(
  conversationId: string,
  message: string,
  /** What was attached in the composer. A picture alone is something to say. */
  files: readonly File[] = [],
  /** `now`: the running turn's next step. `after`: a turn of its own once this one ends. */
  when: When = "now",
): Promise<boolean> {
  if (!conversationId || (!message.trim() && files.length === 0)) return false;
  try {
    const attachments = files.length ? await wireFiles(files) : [];
    const response = await fetch(`/api/chat/${conversationId}/steer`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ message, when, ...(attachments.length ? { attachments } : {}) }),
    });
    if (!response.ok) return false;
    const body = (await response.json()) as { steering?: boolean };
    return Boolean(body.steering);
  } catch {
    // A steer that cannot be delivered is not worth failing a send over — the caller falls
    // back to posting it as a normal message.
    return false;
  }
}

export interface SkillSummary {
  name: string;
  description?: string;
}

/** His skills, for the `/skill` list. Read once when the menu opens rather than held: he can
 *  write a new one mid-conversation, and a stale list would not offer it. */
export async function listSkills(): Promise<SkillSummary[]> {
  const response = await fetch("/api/skills").catch(() => null);
  if (!response || !response.ok) return [];
  const body = (await response.json()) as { skills?: SkillSummary[] } | SkillSummary[];
  const skills = Array.isArray(body) ? body : (body.skills ?? []);
  return skills.filter((one) => one && one.name);
}

/** When a waiting message goes: into the running turn at its next step, or after it ends. */
export type When = "now" | "after";

/**
 * Something said while he works that nothing has taken yet.
 *
 * Typing at a running turn used to make the words vanish — out of the composer, into a queue
 * nobody could see, and back a round later when the model happened to read them. In between there
 * was nothing on screen and no way to tell a steer that had landed from one that was never sent.
 *
 * Both kinds are here now, in the order they were said. What ⌘⏎ holds for after the turn was a
 * slot in this window; it is the server's, in the same list, so it is one per chat rather than
 * one per app, there can be several, and closing the pane does not take them with it.
 */
export interface Waiting {
  id: string;
  text: string;
  /** Names of what came with it, so a message that is only a picture is not an empty row. */
  attached: string[];
  when: When;
}

export async function fetchWaiting(conversationId: string): Promise<Waiting[]> {
  if (!conversationId) return [];
  const response = await fetch(`/api/chat/${conversationId}/steer`);
  if (!response.ok) return [];
  const body = (await response.json()) as { items?: Partial<Waiting>[] };
  return (body.items ?? []).flatMap((one) =>
    typeof one.id === "string"
      ? [{ id: one.id, text: one.text ?? "", attached: one.attached ?? [], when: one.when === "after" ? "after" : "now" }]
      : [],
  );
}

/** Take back one waiting message. False when something had already taken it. */
export async function withdrawSteer(conversationId: string, id: string): Promise<boolean> {
  if (!conversationId || !id) return false;
  const response = await fetch(`/api/chat/${conversationId}/steer/${id}`, { method: "DELETE" });
  if (!response.ok) return false;
  const body = (await response.json()) as { withdrawn?: boolean };
  return Boolean(body.withdrawn);
}

/**
 * Change when a waiting message goes. `now` with nothing running sends it as a turn of its own —
 * which is what lets go of a queue held by a Stop.
 */
export async function moveSteer(conversationId: string, id: string, when: When): Promise<boolean> {
  if (!conversationId || !id) return false;
  const response = await fetch(`/api/chat/${conversationId}/steer/${id}`, {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ when }),
  });
  if (!response.ok) return false;
  const body = (await response.json()) as { moved?: boolean };
  return Boolean(body.moved);
}

/** Take back everything not yet delivered. Reaches nothing a round has already taken. */
export async function withdrawSteers(conversationId: string): Promise<boolean> {
  if (!conversationId) return false;
  const response = await fetch(`/api/chat/${conversationId}/steer`, { method: "DELETE" });
  if (!response.ok) return false;
  const body = (await response.json()) as { withdrawn?: boolean };
  return Boolean(body.withdrawn);
}

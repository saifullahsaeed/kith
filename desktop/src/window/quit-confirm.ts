/**
 * Quitting asks first, and says what is still running.
 *
 * Cmd+Q sits beside Cmd+W, and one slip ended the app without a word (2026-12-17) — with a chat
 * and one of its agents mid-turn. So every quit a person can make goes through here: the app
 * menu, the Dock, the menu-bar item. They all arrive as `before-quit`, which is the one place
 * this is wired (`main.ts`).
 *
 * **What it says about the work has to be true for the server he is on.** A packaged app owns
 * its server and takes it down with it, so running work stops. From a checkout the shell has only
 * attached to a server somebody else started, and that one carries on. Telling the second person
 * their work will stop is as wrong as not telling the first.
 *
 * **It never stands between the machine and a shutdown.** A log-out, a restart, a `kill` from
 * `./run` and a failed start are not slips, and a dialog nobody is there to answer would hold
 * them up. Those call `quitWithoutAsking`.
 */

import { app, dialog, type MessageBoxOptions } from "electron";

import { BACKEND_ORIGIN } from "../config";
import { apiHeaders } from "../server/api-token";
import { ownsServer } from "../server/server-process";
import { getMainWindow } from "./window";

/** What is in flight, as the person would name it. `null` is "could not find out". */
export interface Running {
  chats: { title: string; working: boolean; agents: number }[];
  tasks: string[];
  /** What each is running. */
  terminals: string[];
}

/** Long enough for a busy server, short enough that Cmd+Q still feels like it did something. */
const READ_TIMEOUT_MS = 1_500;
/** Rows named before the rest become a count. */
const NAMED = 5;

type Row = Record<string, unknown>;

/** Chats with a turn running or an agent busy, background tasks that are still alive, and terminals
 *  with something running in them. One sitting at its prompt is not work. */
export function runningFrom(conversations: Row[], processes: Row[], terminals: Row[] = []): Running {
  return {
    chats: conversations
      .map((one) => ({
        title: String(one.title ?? "").replace(/\s+/g, " ").trim() || "A conversation",
        working: one.working === true,
        agents: Number(one.agentsWorking ?? 0),
      }))
      .filter((one) => one.working || one.agents > 0),
    tasks: processes.filter((one) => one.alive === true).map((one) => String(one.name ?? "task")),
    terminals: terminals
      .filter((one) => one.kind === "terminal" && one.busy === true)
      .map((one) => String(one.command || one.name || "a terminal").replace(/\s+/g, " ")),
  };
}

function plural(count: number, one: string): string {
  return `${count} ${one}${count === 1 ? "" : "s"}`;
}

function clipped(text: string): string {
  return text.length > 60 ? `${text.slice(0, 59)}…` : text;
}

/** The dialog's words. Pure, so each case is tested without a window. */
export function quitQuestion(running: Running | null, stopsWork: boolean): MessageBoxOptions {
  const options = { type: "question" as const, buttons: ["Quit", "Cancel"], cancelId: 1, noLink: true };
  if (!running) {
    return {
      ...options,
      defaultId: 1,
      message: "Quit Kith?",
      detail: "Kith could not check whether anything is still running.",
    };
  }
  const { chats, tasks, terminals } = running;
  if (!chats.length && !tasks.length && !terminals.length) {
    return { ...options, defaultId: 0, message: "Quit Kith?", detail: "Nothing is running right now." };
  }
  const lines = chats.slice(0, NAMED).map((one) => {
    const agents = one.agents ? ` (${plural(one.agents, "agent")} working)` : "";
    return `• ${clipped(one.title)}${agents}`;
  });
  if (chats.length > NAMED) lines.push(`• ${plural(chats.length - NAMED, "more chat")}`);
  if (tasks.length) {
    const names = tasks.slice(0, NAMED).map(clipped).join(", ");
    const more = tasks.length > NAMED ? ` and ${tasks.length - NAMED} more` : "";
    lines.push(`• ${plural(tasks.length, "background task")}: ${names}${more}`);
  }
  for (const one of terminals.slice(0, NAMED)) lines.push(`• In a terminal: ${clipped(one)}`);
  if (terminals.length > NAMED) lines.push(`• ${plural(terminals.length - NAMED, "more terminal")}`);
  return {
    ...options,
    type: "warning",
    // Cancel, so a Return pressed in the same slip does not finish the job.
    defaultId: 1,
    message: chats.length ? "Kith is still working. Quit anyway?" : "Quit Kith?",
    detail: [...lines, "", ...consequence(running, stopsWork)].join("\n"),
  };
}

/** What quitting does to the work just listed. Background tasks run in a process group of their
 *  own and nothing stops them with the server, so they outlive the app whoever started it. A
 *  terminal is held open by the server, and ends with it. */
function consequence({ chats, tasks, terminals }: Running, stopsWork: boolean): string[] {
  if ((chats.length || terminals.length) && !stopsWork) {
    return ["The Kith server runs separately, so this carries on after the app quits."];
  }
  return [
    ...(chats.length ? ["Quitting stops Kith in the middle of its work."] : []),
    ...(terminals.length ? ["What is running in a terminal ends with the app."] : []),
    ...(tasks.length ? ["Background tasks keep running after the app quits."] : []),
  ];
}

async function read(path: string): Promise<Row> {
  const response = await fetch(`${BACKEND_ORIGIN}${path}`, {
    headers: apiHeaders(),
    signal: AbortSignal.timeout(READ_TIMEOUT_MS),
  });
  if (!response.ok) throw new Error(String(response.status));
  return (await response.json()) as Row;
}

async function whatIsRunning(): Promise<Running | null> {
  try {
    // Asked now rather than taken from the tray: its state is a refresh behind, and reads a
    // server it cannot reach as "nothing running".
    const [conversations, processes, terminals] = await Promise.all([
      read("/api/conversations?limit=200"),
      read("/api/processes"),
      // A server from before there were terminals has none to lose.
      read("/api/terminals").catch((): Row => ({})),
    ]);
    return runningFrom(
      (conversations.conversations ?? []) as Row[],
      (processes.running ?? []) as Row[],
      (terminals.terminals ?? []) as Row[],
    );
  } catch {
    return null;
  }
}

let approved = false;
let asking = false;

/** Let this quit, and only a quit that is already decided, go straight through. */
export function quitWithoutAsking(): void {
  approved = true;
}

/**
 * Whether a `before-quit` may go ahead. When it may not, the question is on screen, and a yes
 * quits again — approved this time.
 */
export function mayQuit(): boolean {
  if (approved) return true;
  if (!asking) {
    asking = true;
    void confirmQuit().finally(() => {
      asking = false;
    });
  }
  return false;
}

async function confirmQuit(): Promise<void> {
  const options = quitQuestion(await whatIsRunning(), ownsServer());
  // Something else decided while the server was being asked — the machine is shutting down.
  if (approved) return;
  // From the menu bar another app is in front, and the question would open behind it.
  app.focus({ steal: true });
  const window = getMainWindow();
  const shown = window && !window.isDestroyed() && window.isVisible() && !window.isMinimized();
  const { response } = await (shown ? dialog.showMessageBox(window, options) : dialog.showMessageBox(options));
  if (response !== 0) return;
  approved = true;
  app.quit();
}
